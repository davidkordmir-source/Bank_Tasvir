"""End-to-end synthetic fields, independent checkpoints and safety boundaries."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.enums import Resampling
from rasterio.warp import reproject, transform

from bank import catalog, ortho_grid, scan
from test_mosaic import Atlas
from test_ortho_model import make_scene


def field(path, value, *, left=500000, size=80, half=False, dtype='uint16'):
    with rasterio.open(path,'w',driver='GTiff',count=1,width=size,height=size,crs=32632,
                       transform=from_origin(left,4990000,2,2),dtype=dtype,nodata=65535) as ds:
        a = np.full((size,size),value,dtype=dtype)
        if half:
            a[:,size//2:] = 65535
        ds.write(a,1)
        ds.set_band_description(1,'Field reflectance')
        ds.set_band_unit(1,'1')
        ds.scales = (.0001,)
        ds.offsets = (.001,)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


class OrthophotoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.inputs = self.base/'sources'
        self.inputs.mkdir()
        self.db = self.base/'catalog.sqlite'
        catalog.initialize(self.db,Atlas())
        self.scanner = scan.Scanner(self.db,Atlas())
        self.addCleanup(self.scanner.close)
        self.service = self.scanner.ortho
        self.first, self.second = self.inputs/'first.tif', self.inputs/'second.tif'
        field(self.first,0,half=True)
        field(self.second,300)
        self.args = dict(mode='ortho',paths=[str(self.first),str(self.second)],ortho_confirmed=True)

    def submit(self,success=True,action='start',**params):
        state = self.service.request(dict(action=action,**params))
        self.assertEqual(state['phase'],'running')
        self.service.worker.join(20)
        state = self.service.request(dict(action='status'))
        self.assertEqual(state['phase'],'done' if success else 'failed',state['message'])
        return state

    def test_first_valid_exact_grid_masks_calibration_and_stable_bytes(self):
        before = {p:digest(p) for p in self.inputs.iterdir()}
        with patch('socket.socket.connect',side_effect=AssertionError('network')):
            preview = self.submit(action='preview',**self.args)
            self.assertFalse(self.service.folder.exists())
            a = self.submit(preview_job=preview['job'],**self.args)['result']
            b = self.submit(**self.args)['result']
        self.assertEqual(a['coverage'],100)
        self.assertEqual(a['overlap'],50)
        self.assertEqual([i['contribution'] for i in a['inputs']],[50,50])
        self.assertNotEqual(a['path'],b['path'])
        self.assertEqual(a['output_sha256'],b['output_sha256'])
        folder = Path(a['path'])
        self.assertEqual({p.name for p in folder.iterdir()},{'ortho.tif','preview.png','report.json'})
        report = json.loads((folder/'report.json').read_text())
        self.assertIsNone(report['accuracy'])
        self.assertEqual(report['inputs'][0]['sha256'][self.first.name],digest(self.first))
        self.assertEqual(digest(folder/'ortho.tif'),report['output_sha256'])
        with rasterio.open(folder/'ortho.tif') as ds:
            self.assertEqual((ds.width,ds.height,ds.crs.to_epsg()),(80,80,32632))
            self.assertEqual(ds.transform,from_origin(500000,4990000,2,2))
            self.assertEqual(ds.scales,(.0001,))
            self.assertEqual(ds.offsets,(.001,))
            self.assertEqual(ds.descriptions,('Field reflectance',))
            self.assertTrue(np.all(ds.dataset_mask()==255))
            np.testing.assert_array_equal(ds.read(1)[:,:40],0)
            np.testing.assert_array_equal(ds.read(1)[:,40:],300)
        self.assertEqual(before,{p:digest(p) for p in self.inputs.iterdir()})
        flipped = self.submit(**dict(self.args,paths=self.args['paths'][::-1]))['result']
        self.assertEqual(flipped['inputs'][0]['contribution'],100)

    def test_checkpoints_do_not_fit_source_or_rewrite_product(self):
        state = self.submit(**self.args)
        path = Path(state['result']['path'])
        before = {p:digest(p) for p in path.iterdir()}
        points = ['id,lon,lat,column,row']
        for n in (5,12,31):
            lon,lat = transform(32632,4326,[500000+2*n+1],[4990000-2*n-1])
            points.append(f'field-{n},{lon[0]},{lat[0]},{n+1.5},{n-2}')
        check = dict(action='check',job=state['job'])
        for text in ('',points[0],points[0]+'\na,inf,12,1,2','\n'.join([*points,points[-1]]),
                     points[0]+'\na,0,0,2,3',points[0]+'\na,2,3,1000,2'):
            self.submit(False,checkpoints=text,**check)
        result = self.submit(checkpoints='\n'.join(points),**check)['result']
        self.assertEqual(result['accuracy']['count'],3)
        self.assertAlmostEqual(result['accuracy']['rmse'],5.,places=6)
        self.assertAlmostEqual(result['accuracy']['east_bias'],3.,places=6)
        self.assertAlmostEqual(result['accuracy']['north_bias'],4.,places=6)
        self.assertTrue((path/result['check_file']).is_file())
        self.assertEqual(before,{p:digest(p) for p in before})
        with (path/'ortho.tif').open('ab') as f:
            f.write(b'changed')
        self.submit(False,checkpoints='\n'.join(points),**check)

    def test_rpc_coordinates_against_closed_form_and_terrain_holes(self):
        z = np.linspace(5,80,128)[None,:]+np.zeros((128,1))
        z[50:78,50:78] = -9999
        src, dem, _ = make_scene(self.inputs,height=z)
        body = dict(mode='rpc',paths=[str(src)],dem_path=str(dem),heights_confirmed=True,pixel=10)
        result = self.submit(**body)['result']
        self.assertEqual(result['sensor']['origin'],'embedded')
        self.assertEqual(result['terrain']['sha256'][dem.name],digest(dem))
        with rasterio.open(Path(result['path'])/'ortho.tif') as out, rasterio.open(src) as raw:
            mask = out.dataset_mask()
            self.assertEqual(mask[out.height//2,out.width//2],0)
            self.assertEqual(np.count_nonzero(mask),result['valid_pixels'])
            rows,cols = np.where(mask)
            rows,cols = rows[::31],cols[::31]
            x,y = out.transform*(cols+.5,rows+.5)
            lon,lat = map(np.asarray,transform(out.crs,4326,x,y))
            height = 5+75*((lon-10.988)*128/.024-.5)/127
            i = np.floor(64+64*(1.25*(lon-11)/.01+.25*height/200)).astype(int)
            j = np.floor(64-64*1.25*(lat-45)/.01).astype(int)
            np.testing.assert_array_equal(out.read()[:,rows,cols],raw.read()[:,j,i])
        self.assertIsNone(result['accuracy'])
        self.submit(False,mode='ortho',ortho_confirmed=True,paths=[str(src)])

    def test_gdal_reference_warp_with_varying_relief(self):
        # A smooth synthetic landscape. Compare the actual output, not just
        # isolated RPC calls. Fix kernel scales for point-centre interpolation
        # because GDAL otherwise widens the filter on downsampling.
        y,x = np.mgrid[:512,:512]
        src, dem, _ = make_scene(self.inputs,size=512,height=30+50*np.sin(x/78)*np.cos(y/97))
        for method in ('nearest','bilinear'):
            result = self.submit(mode='rpc',paths=[str(src)],dem_path=str(dem),
                                 heights_confirmed=True,method=method,pixel=3.)['result']
            with rasterio.open(src) as raw, rasterio.open(Path(result['path'])/'ortho.tif') as out:
                product = out.read()
                mask = out.dataset_mask() > 0
                expected = np.full(product.shape,-1.,dtype='float64')
                reproject(raw.read(),expected,rpcs=raw.rpcs,src_crs=4326,dst_crs=out.crs,
                          dst_transform=out.transform,dst_nodata=-1,resampling=getattr(Resampling,method),
                          RPC_DEM=str(dem),RPC_DEMINTERPOLATION='bilinear',RPC_DEM_APPLY_VDATUM_SHIFT='NO',
                          ERROR_THRESHOLD=0,XSCALE=1,YSCALE=1,num_threads=1)
                self.assertGreater(mask.sum(),200000)
                np.testing.assert_array_equal(mask,expected[0]>=0)
                np.testing.assert_array_equal(product[:,mask],np.rint(expected[:,mask]))

    def test_rpc_explicit_only_and_errors_not_substituted(self):
        src,dem,rpc = make_scene(self.inputs,embedded=False)
        body = dict(mode='rpc',paths=[str(src)],dem_path=str(dem),heights_confirmed=True)
        for changes in ({},{'heights_confirmed':False,'rpc_json':rpc},{'rpc_json':'{}'},
                        {'dem_path':str(src),'rpc_json':rpc},{'dem_path':'','rpc_json':rpc}):
            self.submit(False,**dict(body,**changes))
        self.assertFalse(self.service.folder.exists())
        r = self.submit(rpc_json=rpc,method='bilinear',epsg=3857,**body)['result']
        self.assertEqual(r['epsg'],3857)
        self.assertEqual(r['sensor']['origin'],'json')
        self.assertGreater(r['coverage'],95)

    def test_active_catalog_inputs_and_preview_invalidation(self):
        self.scanner.start(str(self.inputs))
        self.scanner.worker.join(10)
        with catalog.connection(self.db) as db:
            rows = db.execute("SELECT id,root_id FROM images WHERE root_id>0 ORDER BY id").fetchall()
        args = dict(mode='ortho',ids=[r['id'] for r in rows],ortho_confirmed=True)
        state = self.submit(action='preview',**args)
        self.submit(False,preview_job=state['job'],pixel=3,**args)
        with catalog.connection(self.db) as db, db:
            db.execute('INSERT INTO paused_roots(root_id) VALUES(?)',(rows[0]['root_id'],))
        self.submit(False,**args)
        self.assertFalse(self.service.folder.exists())
        prior = self.submit(action='preview',**self.args)
        field(self.first,777)
        self.submit(False,preview_job=prior['job'],**self.args)
        self.assertFalse(self.service.folder.exists())

    def test_cancellation_exclusion_and_cleanup(self):
        entered, proceed = threading.Event(), threading.Event()
        original = ortho_grid.samples
        def delayed(*args):
            entered.set()
            self.assertTrue(proceed.wait(5))
            return original(*args)
        with patch.object(ortho_grid,'samples',delayed):
            job = self.service.request(dict(action='start',**self.args))
            self.assertTrue(entered.wait(5))
            with self.assertRaises(ValueError):
                self.service.request(dict(action='preview',**self.args))
            with self.assertRaises(ValueError):
                self.service.request(dict(action='cancel',job='different'))
            self.service.request(dict(action='cancel',job=job['job']))
            proceed.set()
            self.service.worker.join(5)
        self.assertEqual(self.service.request({'action':'status'})['phase'],'cancelled')
        self.assertFalse(list(self.service.folder.iterdir()))
        self.submit(**self.args)

    def test_unsafe_and_incompatible_rejected(self):
        link = self.inputs/'alias.tif'
        link.symlink_to(self.first)
        for changes in ({'paths':[str(link)]},{'paths':['https://example.invalid/x.tif']},
                        {'paths':self.args['paths']*2},{'ortho_confirmed':False},
                        {'epsg':4326},{'epsg':32611},{'epsg':32732},{'method':'unsafe'},
                        {'pixel':float('nan')},{'pixel':-1},{'pixel':.001}):
            self.submit(False,**dict(self.args,**changes))
        field(self.second,300,dtype='float32')
        self.submit(False,**self.args)
        self.assertFalse(self.service.folder.exists())
        field(self.second,300)
        self.service.folder.symlink_to(self.inputs,target_is_directory=True)
        self.submit(False,**self.args)
        self.assertEqual(len(list(self.inputs.iterdir())),3)

    def test_bilinear_honors_mask_edges_and_physical_zero(self):
        # A nominally valid GDAL dataset mask must not unmask the nodata sentinel.
        with rasterio.open(self.first,'r+') as writer:
            writer.write_mask(np.full(writer.shape,255,'uint8'))
        with rasterio.open(self.first) as ds:
            x = np.asarray([[.5,39.,39.5,40.5]])
            out,valid = ortho_grid.samples(ds,x,np.zeros_like(x),np.ones_like(x,bool),'bilinear',lambda:None)
            self.assertEqual(valid.tolist(),[[True,True,False,False]])
            self.assertEqual(out.sum(),0)
        with rasterio.open(self.second,'r+') as ds:
            ds.write(np.broadcast_to(np.arange(ds.width,dtype='uint16')*4,ds.shape),1)
        with rasterio.open(self.second) as ds:
            out,valid = ortho_grid.samples(ds,x,np.zeros_like(x),np.ones_like(x,bool),'bilinear',lambda:None)
            np.testing.assert_array_equal(out[0],x*4)
            self.assertTrue(valid.all())
