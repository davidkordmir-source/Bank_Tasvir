"""Optional online QA only. Extract fixed public test areas, never application data.

Usage: python tools/world_sample.py path/to/scratch-directory
"""
import gzip
import json
import math
import subprocess
import sys
from pathlib import Path

from pmtiles import tile, writer

URL = "https://build.protomaps.com/20260811.pmtiles"
SIZE = 137295889397
CITIES = {
    "baghdad": (44.40,33.32), "warsaw": (21.012,52.230), "saopaulo": (-46.638,-23.548),
    "nairobi": (36.821,-1.286), "tokyo": (139.766,35.681),
}


def extract(folder):
    folder.mkdir(parents=True, exist_ok=True)

    def fetch(offset,length):
        path = folder/f"{offset}-{length}.bin"
        if not path.exists():
            end = offset+length-1
            result = subprocess.run(["curl","-fsSL","--max-time","90","--retry","2",
                "--max-filesize",str(length),"-r",f"{offset}-{end}","-D","-",URL],check=True,stdout=subprocess.PIPE)
            data = result.stdout[-length:]
            headers = result.stdout[:-length].lower()
            assert f"content-range: bytes {offset}-{end}/{SIZE}".encode() in headers
            path.write_bytes(data)
        assert path.stat().st_size==length
        return path.read_bytes()

    first = fetch(0,16384)
    header = tile.deserialize_header(first)
    print(header,flush=True)
    meta = json.loads(gzip.decompress(fetch(header['metadata_offset'],header['metadata_length'])))
    assert meta["name"]=="Protomaps Basemap" and meta["version"]=="4.15.1"
    root = tile.deserialize_directory(first[127:127+header['root_length']])
    leaves = {}
    requests = {}
    for city,(lon,lat) in CITIES.items():
        for z in ([14,15] if city=="baghdad" else [15]):
            x = int((lon+180)/360 * 2**z)
            y = int((1-math.asinh(math.tan(math.radians(lat)))/math.pi) * 2**(z-1))
            for dx in range(-2,3):
                for dy in range(-2,3):
                    key = tile.zxy_to_tileid(z,x+dx,y+dy)
                    leaf = tile.find_tile(root,key)
                    pos = header["leaf_directory_offset"]+leaf.offset
                    if pos not in leaves:
                        leaves[pos] = tile.deserialize_directory(fetch(pos,leaf.length))
                        print("leaf",pos,leaf.length,len(leaves[pos]),flush=True)
                    entry = tile.find_tile(leaves[pos],key)
                    requests[key]=(header['tile_data_offset']+entry.offset,entry.length)
            print(city,z,x,y,requests[tile.zxy_to_tileid(z,x,y)],flush=True)
    groups=[]
    for k,(p,n) in sorted(requests.items(),key=lambda t:t[1]):
        if groups and p<=groups[-1][1]+8192 and p+n-groups[-1][0]<2000000:
            groups[-1][1]=max(p+n,groups[-1][1])
            groups[-1][2].append(k)
        else:
            groups.append([p,p+n,[k]])
    contents = {}
    for idx,(p,end,keys) in enumerate(groups):
        raw=fetch(p,end-p)
        for k in keys:
            off,n=requests[k]
            data=raw[off-p:off-p+n]
            assert gzip.decompress(data)
            contents[k]=data
        print(idx+1,len(groups),p,end-p,flush=True)
    with writer.write(folder/"sample.pmtiles") as out:
        for k,v in sorted(contents.items()):
            out.write_tile(k,v)
        out.finalize(header,meta)
    print("Real tiles",len(contents),"total range bytes",sum(f.stat().st_size for f in folder.glob("*.bin")))


if __name__=="__main__":
    extract(Path(sys.argv[1]))
