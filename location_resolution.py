"""Local Census Gazetteer city/town/ZCTA origins; never geocodes event venues."""
import argparse
import csv
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import re
import unicodedata
import zipfile
import event_db as d

BASE='https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/'
FILES={'place':'2025_Gaz_place_national.zip','town':'2025_Gaz_cousubs_national.zip',
       'zip':'2025_Gaz_zcta_national.zip','state':'2025_Gaz_state_national.zip'}
DIRECTORY=d.ROOT/'data/location-resolution'
INDEX=DIRECTORY/'census-2025.json'


def normalized(value):
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',value).encode('ascii','ignore').decode().casefold()).split())


def prepare(client=None):
    if INDEX.exists():
        load();return {'status':'cached','requests':0,'rows':len(load()['rows'])}
    from source_onboarding import PublicClient
    client=client or PublicClient(budget=5)
    rows=[];sources={};states={}
    for kind,filename in FILES.items():
        body,meta=client.get(BASE+filename)
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            members=[n for n in archive.infolist() if n.filename.endswith('.txt')]
            if len(members)!=1 or members[0].file_size>20_000_000:raise ValueError('Unexpected bounded Census archive')
            text=archive.read(members[0]).decode('utf-8-sig')
        reader=csv.DictReader(io.StringIO(text),delimiter='|' if '|' in text.splitlines()[0] else '\t')
        sources[kind]=meta
        for raw in reader:
            record={k.strip():v.strip() for k,v in raw.items()}
            lat,lon=float(record['INTPTLAT']),float(record['INTPTLONG'])
            if not -90<=lat<=90 or not -180<=lon<=180:raise ValueError('Invalid Census point')
            if kind=='state':states[record['USPS']]=record['NAME'];continue
            name=record['GEOID'] if kind=='zip' else record['NAME']
            rows.append([kind,record['GEOID'],name,record.get('USPS',''),lat,lon])
    data={'provider':'US Census Gazetteer 2025','sources':sources,'states':states,'rows':rows,
        'point_type':'Census internal representative point, not a street address or event venue',
        'limitation':'ZCTAs approximate ZIP areas; ZIP codes without a ZCTA and places outside the US are not covered.'}
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    d.write(INDEX,data)
    d.write(DIRECTORY/'manifest.json',{'sha256':hashlib.sha256(INDEX.read_bytes()).hexdigest(),'sources':sources})
    load.cache_clear()
    return {'status':'prepared','requests':len(client.log),'rows':len(rows),'archives':len(sources)}


@lru_cache(maxsize=1)
def load():
    if not INDEX.exists():raise ValueError('Local Census place/ZIP data is unavailable. Run python location_resolution.py --prepare, or explicitly confirm manual coordinates.')
    manifest=json.loads((DIRECTORY/'manifest.json').read_text(encoding='utf-8'))
    body=INDEX.read_bytes()
    if hashlib.sha256(body).hexdigest()!=manifest['sha256']:raise ValueError('Local location index checksum mismatch')
    return json.loads(body)


def candidate(row):
    kind,geoid,name,state,lat,lon=row
    source=load()['sources'][kind]
    label=('ZIP '+name+' (Census ZCTA)') if kind=='zip' else name+', '+state
    return {'id':kind+':'+geoid,'label':label,'latitude':lat,'longitude':lon,
        'region_codes':['US-'+state] if state else [],'country_code':'US',
        'provenance':{'provider':'US Census Gazetteer 2025','source_url':source['url'],
            'snapshot':source['snapshot'],'sha256':source['sha256'],'geoid':geoid,'kind':kind,
            'verification':'published_Census_representative_origin_point',
            'precision':'area representative point, not an address or event venue',
            'region_codes':['US-'+state] if state else [],'country_code':'US'}}


def lookup(query):
    query=' '.join(str(query).split())
    if not 2<=len(query)<=120:raise ValueError('Enter a US city/town with state, or a five-digit ZIP')
    data=load();state=None;q=normalized(query)
    for code,name in data['states'].items():
        for suffix in (normalized(name),code.casefold()):
            if q.endswith(' '+suffix):q=q[:-len(suffix)].strip();state=code;break
        if state:break
    is_zip=bool(re.fullmatch(r'\d{5}',query));matches=[]
    for row in data['rows']:
        kind,geoid,name,code,*_=row
        if is_zip:
            if kind=='zip' and geoid==query:matches.append(row)
            continue
        if kind=='zip' or state and code!=state:continue
        full=normalized(name);base=re.sub(r' (?:city|town|township|village|borough|cdp|municipality)$','',full)
        if q in (full,base):matches.append(row)
    seen=set();result=[]
    for row in sorted(matches,key=lambda r:(r[0]!='place',r[3],r[2],r[1])):
        key=(normalized(row[2]),row[3],round(row[4],4),round(row[5],4))
        if key in seen:continue
        seen.add(key);result.append(candidate(row))
    return {'query':query,'candidates':result[:25],'total_matches':len(result),
        'confirmation_required':True,'provider':'US Census Gazetteer 2025',
        'diagnostic':None if result else 'No exact city/town/ZCTA match. Add a state or use explicitly verified manual coordinates.',
        'attribution':'US Census Bureau; representative origin points, not venue geocoding.'}


def verify(identifier,label,lat,lon):
    row=next((r for r in load()['rows'] if r[0]+':'+r[1]==identifier),None)
    if row is None:raise ValueError('Location choice is not in the verified local Census index')
    selected=candidate(row)
    if selected['label']!=label or abs(selected['latitude']-lat)>1e-9 or abs(selected['longitude']-lon)>1e-9:
        raise ValueError('Location name and coordinates do not match the confirmed Census choice')
    return selected['provenance']


def region_codes(preferences):
    codes=(preferences.get('location_provenance') or {}).get('region_codes',[])
    if codes:return codes
    try:
        states={r[3] for r in load()['rows'] if r[3] and abs(r[4]-preferences['latitude'])<1e-9 and abs(r[5]-preferences['longitude'])<1e-9}
        return ['US-'+next(iter(states))] if len(states)==1 else []
    except (ValueError,KeyError):return []


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prepare',action='store_true');parser.add_argument('--query')
    args=parser.parse_args()
    if args.prepare:print(d.dump(prepare()))
    elif args.query:print(d.dump(lookup(args.query)))
    else:parser.error('Use --prepare once, or --query "City, ST"')
