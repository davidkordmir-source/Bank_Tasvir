"""Projection, version safety, bounded navigation and explicit DEM behavior."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from threading import Event
from io import BytesIO

import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from bank import globe, geo

AREA = (46.9,31.9,47.1,32.1)


def scene(path, dem=False, projected=False):
    crs = "EPSG:3857" if projected else "EPSG:4326"
    bounds = transform_bounds("EPSG:4326",crs,*AREA)
    if dem:
        y,x = np.mgrid[-1:1:128j,-1:1:128j]
        values = (2400*np.exp(-15*x*x-8*y*y))[None].astype("int16")
        values[:,10:30,:10] = -9999
    else:
        values = np.broadcast_to(np.array([25,157,82],dtype="uint8")[:,None,None],(3,128,128))
    with rasterio.open(path,"w",driver="GTiff",dtype=values.dtype,width=128,height=128,count=len(values),
                       crs=crs,transform=from_bounds(*bounds,128,128),nodata=-9999 if dem else None) as ds:
        ds.write(values)
        outline = geo.footprint(ds)["outline"]
    st = path.stat()
    return dict(name=path.name,path=str(path),mtime=st.st_mtime_ns,size=st.st_size,file_key=None,
                crs=crs,lon=47,lat=32,west=AREA[0],south=AREA[1],east=AREA[2],north=AREA[3],
                bands=len(values),geo_state="native",outline=outline)


class Globe(unittest.TestCase):
    def test_world(self):
        lon,lat,z = globe.coordinates((179.9,31,3),31)
        self.assertAlmostEqual(lon[15,15],179.9)
        self.assertAlmostEqual(lat[15,15],31)
        self.assertGreater(lat[14,15],lat[15,15])
        self.assertLess(lon[15,16],-177)
        self.assertEqual(z[15,15],1)
        self.assertEqual(globe.fit((179,-1,-179,1))[0],-180)
        for params in [dict(lon=181),dict(lat="nan"),dict(scale=1e16),dict(scale=0)]:
            with self.assertRaises(ValueError):
                globe.camera(params)

    def test_raster_and_terrain(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(globe,"SIZE",160):
            image = scene(Path(tmp)/"landscape.tif",projected=True)
            dem = scene(Path(tmp)/"heights.tif",dem=True)
            params = dict(zip(("lon","lat","scale"),globe.fit(AREA)))
            png = globe.frame(None,params,image)
            center = Image.open(BytesIO(png)).getpixel((80,80))
            np.testing.assert_allclose(center,(25,157,82,255),atol=1)
            inclined = globe.render(None,params,image,dem)
            self.assertGreater(np.count_nonzero(inclined[:,:,3]),6000)
            self.assertLess(np.count_nonzero(inclined[:,:,3]),18000)
            rotated = globe.render(None,dict(params,bearing=45),image,dem)
            self.assertFalse(np.array_equal(inclined,rotated))
            with self.assertRaises(ValueError):
                globe.render(None,params,image,image)
            for invalid in [{"manual":1},{"geo_state":"missing"},{"mtime":7}]:
                with self.assertRaises(ValueError):
                    globe.render(None,params,dict(image,**invalid))
            x,y,z = globe.coordinates((47,32,535),160)
            grid = globe.raster(dem,x,y,z>0,Event(),True)
            self.assertTrue(np.isnan(grid).any())
            self.assertGreater(np.nanmax(grid),2300)

    def test_terrain_over_loopback(self):
        """Exercise the same PNG endpoint as the browser with an actual scan."""
        from http.client import HTTPConnection
        from threading import Thread
        from bank import catalog
        from bank.server import LocalServer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"scenes"
            folder.mkdir()
            scene(folder/"dem.tif",dem=True)
            scene(folder/"local.tif",projected=True)
            with LocalServer(root,0) as server:
                server.scanner.start(str(folder))
                server.scanner.worker.join(timeout=90)
                with catalog.connection(server.database) as db:
                    ids = dict(db.execute("SELECT name,id FROM images WHERE root_id>0"))
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    params = f"lon=47&lat=32&scale=450&bearing=45&dem={ids['dem.tif']}&id={ids['local.tif']}"
                    conn = HTTPConnection(*server.server_address,timeout=90)
                    try:
                        conn.request("GET","/api/globe?"+params)
                        result = conn.getresponse()
                        pixels = result.read()
                        self.assertEqual(result.status,200,pixels[:100])
                        self.assertTrue(result.getheader("Content-Type").startswith("image/png"))
                        image = Image.open(BytesIO(pixels))
                        self.assertEqual(image.size,(globe.SIZE,globe.SIZE))
                        self.assertEqual(image.getchannel("A").getextrema(),(0,255))
                    finally:
                        conn.close()
                finally:
                    server.shutdown()
                    thread.join()
