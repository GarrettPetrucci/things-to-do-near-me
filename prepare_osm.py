"""Workspace-only preparation of one public NJ extract and a small optional PBF reader."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime,timezone
from urllib.request import Request,urlopen
import event_db as d

URL='https://download.geofabrik.de/north-america/us/new-jersey-latest.osm.pbf'
UA='ThingsToDoNearMe/0.4 (bounded local OSM place discovery)'
VERSION='4.3.2'


def get(url):return urlopen(Request(url,headers={'User-Agent':UA}),timeout=45)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--download',action='store_true');args=parser.parse_args()
    root=d.ROOT/'data/geography';root.mkdir(exist_ok=True)
    requests=0
    if importlib.util.find_spec('osmium') is None:
        wheels=d.ROOT/'.tools/wheels';wheels.mkdir(exist_ok=True)
        with get(f'https://pypi.org/pypi/osmium/{VERSION}/json') as response:metadata=json.load(response);requests+=1
        name=f'osmium-{VERSION}-cp311-cp311-win_amd64.whl'
        wheel=next(item for item in metadata['urls'] if item['filename']==name)
        path=wheels/name
        if not path.exists():
            with get(wheel['url']) as response:path.write_bytes(response.read(10_000_001));requests+=1
        if hashlib.sha256(path.read_bytes()).hexdigest()!=wheel['digests']['sha256']:raise RuntimeError('Reader wheel checksum mismatch')
        temporary=d.ROOT/'.tools/geo-tmp';temporary.mkdir(exist_ok=True)
        env={**os.environ,'TMP':str(temporary),'TEMP':str(temporary),'PYTHONDONTWRITEBYTECODE':'1'}
        subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-index','--no-deps','--no-compile','--target',str(d.ROOT/'.vendor'),str(path)],cwd=d.ROOT,env=env,check=True)
        d.write(root/'reader-install.json',{'package':'osmium','version':VERSION,'wheel':name,'sha256':wheel['digests']['sha256'],'bytes':path.stat().st_size,'setup_http_requests':requests})
    target=root/'new-jersey-latest.osm.pbf';manifest=root/'extract.json'
    if target.exists() and manifest.exists():
        info=json.loads(manifest.read_text(encoding='utf-8'))
        digest=hashlib.sha256()
        with target.open('rb') as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
        if digest.hexdigest()!=info['sha256']:raise RuntimeError('Existing dataset checksum mismatch; not automatically downloading another')
        print(d.dump({'status':'reused','dataset':str(target.relative_to(d.ROOT)),'sha256':info['sha256']}));return
    if not args.download:raise SystemExit('No local extract; pass --download once after reviewing the public dataset size.')
    if target.exists() or target.with_suffix('.partial').exists():raise RuntimeError('Partial or unmanifested extract exists; inspect before retrying a download')
    with get(URL+'.md5') as response:expected=response.read(1000).decode().split()[0];requests+=1
    partial=target.with_suffix('.partial');md5=hashlib.md5();sha=hashlib.sha256();size=0
    with get(URL) as response,partial.open('wb') as stream:
        length=int(response.headers.get('Content-Length') or 0)
        if length>220_000_000:raise RuntimeError('Dataset larger than the bounded 220MB download allowance')
        modified=response.headers.get('Last-Modified')
        for chunk in iter(lambda:response.read(1024*1024),b''):
            size+=len(chunk)
            if size>220_000_000:raise RuntimeError('Dataset byte allowance exceeded')
            stream.write(chunk);md5.update(chunk);sha.update(chunk)
    if md5.hexdigest()!=expected or length and size!=length:raise RuntimeError('Dataset checksum/length mismatch; partial retained for inspection')
    partial.replace(target)
    info={'source_url':URL,'source_page':'https://download.geofabrik.de/north-america/us/new-jersey.html',
        'downloaded_at':datetime.now(timezone.utc).isoformat(),'last_modified':modified,'bytes':size,'md5':expected,'sha256':sha.hexdigest(),
        'attribution':'© OpenStreetMap contributors','license':'ODbL 1.0','license_url':'https://opendatacommons.org/licenses/odbl/1-0/',
        'copyright_url':'https://www.openstreetmap.org/copyright','setup_http_requests_excluding_dataset':requests,'dataset_downloads':1}
    d.write(manifest,info);print(d.dump(info))


if __name__=='__main__':main()
