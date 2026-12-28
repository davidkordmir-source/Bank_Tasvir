"""Civilian synthetic field rasters. Only the open JPEG 2000 decoder is required."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import rasterio.shutil
from rasterio.enums import ColorInterp

from bank import catalog, ortho_export, scan, wavelet
from bank.safety import open_raster, open_tiff
from test_mosaic import Atlas
from test_ortho_model import make_scene
import numpy as np
import rasterio
from rasterio.transform import from_origin

from bank.safety import OPTIONS


def make_jp2(path, *, size=128, georef=True, left=500000, value=36):
    """Create a real reversible single-band JP2 or a raw JPEG 2000 codestream."""
    params = dict(driver="JP2OpenJPEG", width=size, height=size, count=1,
                  dtype="uint16", REVERSIBLE="YES", QUALITY=100, YCBCR420="NO",
                  CODEC="JP2" if path.suffix.lower()==".jp2" else "J2K")
    if georef:
        params.update(crs=32632,transform=from_origin(left,4990000,2,2))
    with rasterio.Env(**OPTIONS,OPJ_NUM_THREADS="1"),rasterio.open(path,"w",**params) as ds:
        ds.write(np.full(ds.shape,value,dtype="uint16"),1)
    return path


class FormatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root/'fields'
        self.src.mkdir()
        self.db = self.root/'catalog.sqlite'
        catalog.initialize(self.db,Atlas())
        self.scanner = scan.Scanner(self.db,Atlas())
        self.addCleanup(self.scanner.close)
        self.service = self.scanner.ortho

    def run_job(self,ok=True,**params):
        args = dict(mode='ortho',action='start',ortho_confirmed=True,output='jp2')
        args.update(params)
        state = self.service.request(args)
        self.assertEqual(state['phase'],'running')
        self.service.worker.join(30)
        state = self.service.request({'action':'status'})
        self.assertEqual(state['phase'],'done' if ok else 'failed',state['message'])
        return state['result'] if ok else state['message']

    def compare(self,result):
        folder = Path(result['path'])
        extra = result['extra']
        self.assertTrue(extra['lossless'] and extra['grid_and_mask_verified'])
        self.assertEqual(extra['sha256'],hashlib.sha256((folder/'ortho.jp2').read_bytes()).hexdigest())
        self.assertEqual({p.name for p in folder.iterdir()},{'ortho.tif','ortho.jp2','report.json','preview.png'})
        self.assertEqual(json.loads((folder/'report.json').read_text())['extra'],extra)
        with open_raster(folder/'ortho.jp2') as jp, open_tiff(folder/'ortho.tif') as master:
            self.assertEqual(jp.crs,master.crs)
            self.assertEqual(jp.shape,master.shape)
            self.assertEqual(jp.transform,master.transform)
            self.assertEqual(jp.dtypes[:master.count],master.dtypes)
            np.testing.assert_array_equal(jp.read(master.indexes),master.read())
            np.testing.assert_array_equal(jp.dataset_mask()>0,master.dataset_mask()>0)

    def test_mixed_archive_rename_and_non_destructive_mosaic(self):
        first = make_jp2(self.src/'آب.JP2',value=0)
        second = self.src/'woods.tif'
        with rasterio.open(second,'w',driver='GTiff',width=128,height=128,count=1,crs=32632,
                           transform=from_origin(500128,4990000,2,2),dtype='uint16') as ds:
            ds.write(np.full(ds.shape,1234,'uint16'),1)
        original = first.read_bytes(),second.read_bytes()
        self.scanner.start(str(self.src))
        self.scanner.worker.join(10)
        with catalog.connection(self.db) as db:
            ids = {row['name']:row['id'] for row in db.execute('SELECT id,name FROM images WHERE root_id>0')}
        with patch('socket.socket.connect',side_effect=AssertionError('network')):
            result = self.run_job(ids=[ids[first.name],ids[second.name]])
            self.compare(result)
        self.assertEqual([e['driver'] for e in result['inputs']],['JP2OpenJPEG','GTiff'])
        self.assertEqual(result['coverage'],100)
        with open_raster(Path(result['path'])/'ortho.jp2') as ds:
            self.assertEqual(ds.shape,(128,192))
            np.testing.assert_array_equal(ds.read(1)[:,:128],0)
            np.testing.assert_array_equal(ds.read(1)[:,128:],1234)
            self.assertTrue(ds.dataset_mask().all())
        self.assertEqual(original,(first.read_bytes(),second.read_bytes()))
        renamed = first.rename(self.src/'renamed.jp2')
        self.scanner.run(self.src,1,set())
        with catalog.connection(self.db) as db:
            row = db.execute('SELECT name,geo_state FROM images WHERE id=?',(ids[first.name],)).fetchone()
            self.assertEqual(tuple(row),(renamed.name,'native'))
        renamed.rename(self.root/'unlinked.jp2')
        pending = self.scanner.run(self.src,1,set())
        self.scanner.run(self.src,1,pending)
        self.run_job(False,ids=[ids[first.name]])

    def test_embedded_rpc_and_height_without_sidecars(self):
        raw,dem,rpc = make_scene(self.src,size=256)
        path = self.src/'river.jp2'
        with rasterio.Env(**wavelet.OFFLINE),rasterio.open(raw) as ds:
            rasterio.shutil.copy(ds,path,driver='JP2OpenJPEG',REVERSIBLE='YES',QUALITY='100',
                                 GeoJP2='YES',GMLJP2='NO')
        args = dict(mode='rpc',paths=[str(path)],dem_path=str(dem),heights_confirmed=True)
        self.run_job(False,**args,rpc_json=rpc)
        self.run_job(False,paths=[str(path)])
        with patch('socket.socket.connect',side_effect=AssertionError('network')):
            result = self.run_job(**args)
            self.compare(result)
        self.assertEqual(result['sensor']['origin'],'embedded')
        self.assertTrue(result['extra']['alpha_added'])
        self.assertTrue(80<result['coverage']<100)
        reference = self.run_job(**dict(args,paths=[str(raw)],output='tif'))
        self.assertEqual(reference['output_sha256'],result['output_sha256'])

    def test_codestream_needs_explicit_model_and_dem(self):
        raw,dem,rpc = make_scene(self.src)
        for ext in ('j2k','jpc','j2c','jp2'):
            path = make_jp2(self.src/('field.'+ext),georef=False,value=0)
            with open_raster(path) as ds:
                self.assertFalse(ds.crs)
            self.run_job(False,paths=[str(path)])
        args = dict(mode='rpc',paths=[str(path)],dem_path=str(dem),heights_confirmed=True)
        (self.src/'field.RPB').write_text(rpc)
        self.assertIn('RPC',self.run_job(False,**args))
        self.run_job(False,**args,rpc_json='{"LINE_OFF":1}')
        self.run_job(False,**dict(args,dem_path=str(path)),rpc_json=rpc)
        self.run_job(False,**dict(args,heights_confirmed=False),rpc_json=rpc)
        data = json.loads(rpc)
        xml = '<RPC>'+''.join(f'<{k}>{v}</{k}>' for k,v in data.items())+'</RPC>'
        result = self.run_job(**args,rpc_json=xml)
        self.assertEqual(result['sensor']['origin'],'xml')
        self.assertEqual(result['sensor']['supplied_sha256'],hashlib.sha256(xml.encode()).hexdigest())
        self.compare(result)
        with open_raster(Path(result['path'])/'ortho.jp2') as ds:
            self.assertEqual(ds.colorinterp[-1],ColorInterp.alpha)
            self.assertTrue(np.all(ds.read(1)==0))
            self.assertEqual(np.count_nonzero(ds.read(2)),result['valid_pixels'])

    def test_driver_and_licence_gates(self):
        ecw = self.src/'forest.ecw'
        ecw.write_bytes(b'not an ECW data file')
        jp = make_jp2(self.src/'field.jp2')
        with patch.object(wavelet,'_drivers',return_value={}),patch.dict(os.environ,{'BANK_TASVIR_ECW':'1'}):
            status = self.service.request({'action':'formats'})
            self.assertFalse(any(status[k] for k in ('jp2','ecw','ecw_write','jp2_write')))
            self.assertIn('GeoTIFF',status['ecw_help'])
            self.assertIn('ECW',self.run_job(False,paths=[str(ecw)],output='tif'))
            self.assertIn('ECW',self.run_job(False,paths=[str(jp)],output='ecw'))
            self.assertIn('JP2OpenJPEG',self.run_job(False,paths=[str(jp)],output='tif'))
            self.assertIn('JP2OpenJPEG',self.run_job(False,paths=[str(jp)]))
            # Visible in diagnostics even with no decoder. Reading is still opt-in.
            self.assertIn(str(ecw),list(scan.inventory(self.src,Event())[0]))
        with patch.object(wavelet,'_drivers',return_value={'ECW':False}),patch.dict(
                os.environ,{'BANK_TASVIR_ECW':'1','BANK_TASVIR_ECW_WRITE':'1'}):
            self.assertTrue(wavelet.formats()['ecw'])
            self.assertFalse(wavelet.formats()['ecw_write'])
            self.assertIn('مجوز',self.run_job(False,paths=[str(ecw)],output='tif'))
            self.assertIn('ECW',self.run_job(False,paths=[str(jp)],output='ecw'))
        with patch.object(wavelet,'_drivers',return_value={'ECW':True}),patch.dict(
                os.environ,{'BANK_TASVIR_ECW':'0','BANK_TASVIR_ECW_WRITE':'1'}):
            self.assertFalse(wavelet.formats()['ecw'])
            self.assertFalse(wavelet.formats()['ecw_write'])
            with patch.dict(os.environ,{'BANK_TASVIR_ECW':'1'}):
                with self.assertRaisesRegex(ValueError,'مجوز'):
                    ortho_export.selection({'output':'ecw'})
        self.assertFalse(self.service.folder.exists())

    def test_block_unsafe_or_ambiguous_image_sources(self):
        original = make_jp2(self.src/'real.jp2')
        raw = original.read_bytes()
        p = self.src/'bad.jp2'
        def boxed(kind,data):
            return struct.pack('>I4s',8+len(data),kind)+data
        code = raw.index(wavelet.SIZ)
        huge = bytearray(raw)
        for off in (8,12,24,28):
            struct.pack_into('>I',huge,code+off,100000)
        for data in (b'<VRTDataset/>',raw[:100],raw+boxed(b'xml ',b'<!DOCTYPE bad>'),
                     raw+boxed(b'asoc',b'<m xlink:href="https://example.invalid/data"/>'),
                     raw+boxed(b'ftbl',b'x'),raw+boxed(b'jp2c',raw[code:]),huge):
            p.write_bytes(data)
            with patch('rasterio.open',side_effect=AssertionError('unexpected decode')),self.assertRaises(ValueError):
                with open_raster(p):
                    self.fail()
        alias = self.src/'alias.jp2'
        alias.symlink_to(original)
        self.run_job(False,paths=[str(alias)])
        Path(str(original)+'.msk').symlink_to(original)
        self.run_job(False,paths=[str(original)])
        self.run_job(False,paths=['https://example.invalid/bad.jp2'])
        self.run_job(False,paths=['/vsicurl/http://example.invalid/bad.jp2'])
        self.assertFalse(self.service.folder.exists())

    def test_output_type_and_preview_change_and_verify_failure(self):
        src = make_jp2(self.src/'a.jp2')
        args = dict(paths=[str(src)])
        self.run_job(action='preview',**args)
        job = self.service.request({'action':'status'})['job']
        self.run_job(False,output='tif',preview_job=job,**args)
        self.run_job(False,output='../outside',**args)
        for dtype in ('float32','int16','uint16'):
            path = self.src/(dtype+'.tif')
            with rasterio.open(path,'w',driver='GTiff',width=128,height=128,count=1,crs=32632,
                               transform=from_origin(500000,4990000,2,2),dtype=dtype) as ds:
                ds.write(np.full(ds.shape,10,dtype=dtype),1)
                if dtype=='uint16':
                    ds.scales=(0.0001,)
            self.run_job(False,paths=[str(path)])
        self.assertFalse(self.service.folder.exists())
        with patch.object(ortho_export,'create_copy',side_effect=lambda ds,path,**kw: make_jp2(path,value=1)):
            self.assertIn('ماسک',self.run_job(False,**args))
        self.assertEqual(list(self.service.folder.iterdir()),[])
        self.compare(self.run_job(**args))

    def test_large_tiled_reversible_roundtrip(self):
        path = self.src/'field.jp2'
        with rasterio.Env(**wavelet.OFFLINE),rasterio.open(path,'w',driver='JP2OpenJPEG',width=1280,height=1152,
                crs=32632,transform=from_origin(500000,4990000,2,2),dtype='uint16',count=1,
                REVERSIBLE='YES',QUALITY=100,BLOCKXSIZE=256,BLOCKYSIZE=256) as ds:
            y,x = np.mgrid[:1152,:1280]
            a = ((x*32+y*9)%65536).astype('uint16')
            ds.write(a,1)
        result = self.run_job(paths=[str(path)])
        self.compare(result)
        with open_raster(Path(result['path'])/'ortho.jp2') as ds:
            np.testing.assert_array_equal(ds.read(1),a)
