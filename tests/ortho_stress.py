"""Offline bounded-memory integration exercise on a synthetic meadow and height grid."""
from pathlib import Path
import tempfile
import time

import rasterio

from bank import catalog, scan
from test_mosaic import Atlas
from test_ortho_model import make_scene


def main(size=4096):
    with tempfile.TemporaryDirectory() as name:
        base = Path(name)
        image, dem, _ = make_scene(base/'inputs',size=size)
        database = base/'catalog.sqlite'
        catalog.initialize(database,Atlas())
        scanner = scan.Scanner(database,Atlas())
        body = dict(mode='rpc',paths=[str(image)],dem_path=str(dem),method='bilinear',heights_confirmed=True)
        try:
            for action in ('preview','start'):
                t = time.monotonic()
                s = scanner.ortho.request(dict(body,action=action))
                assert s['phase']=='running'
                scanner.ortho.worker.join(600)
                s = scanner.ortho.request(dict(action='status'))
                assert s['phase']=='done', s['message']
                r = s['result']
                assert r['sample_count'] <= 640*640 if action=='preview' else r['sample_count']==r['width']*r['height']
                assert 85 < r['coverage'] < 100
                print(action,size,r['width'],r['height'],r['sample_count'],r['coverage'],time.monotonic()-t,flush=True)
                body['preview_job'] = s['job']
            with rasterio.open(Path(r['path'])/'ortho.tif') as ds:
                assert ds.block_shapes[0]==(256,256) and ds.crs.to_epsg()==32632
                assert sum(int((ds.dataset_mask(window=win)>0).sum()) for _,win in ds.block_windows(1))==r['valid_pixels']
        finally:
            scanner.close()


if __name__=='__main__':
    main()
