"""Two streamed passes over a local OSM extract; no GIS server or network calls."""
from collections import Counter,defaultdict,deque
import hashlib
import json
import math
from pathlib import Path
import re
import event_db as d

PLACE_KEYS=('tourism','leisure','amenity','shop','craft','sport','club','historic','natural','landuse','place','office')


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for part in iter(lambda:source.read(1024*1024),b''):digest.update(part)
    return digest.hexdigest()


def ordered(places):
    """Soft activity hints within broad tag families; unknown types are never excluded."""
    groups=defaultdict(list)
    hints=re.compile(r'\b(?:event|classes|tours|wine|farm|brewery|arts|music|dance|sports|games|market|museum|workshop)\b',re.I)
    for place in places:
        if place.get('website'):groups[place['bucket'].split(':')[0]].append(place)
    queues={}
    for family,rows in groups.items():
        queues[family]=deque(sorted(rows,key=lambda p:(-bool(hints.search(' '.join(p['tags'].values()).replace('_',' '))),p['distance'],p['external_id'])))
    output=[]
    while queues:
        for family in sorted(queues):
            output.append(queues[family].popleft())
            if not queues[family]:del queues[family]
    return output


def extract(path,lat,lon,radius,use_cache=True):
    from dynamic_discovery import canonical,distance,ATTRIBUTION
    import osmium
    path=Path(path).resolve()
    if not path.is_relative_to(d.ROOT) or not path.is_file():raise ValueError('OSM input must be an existing workspace file')
    if not all(map(math.isfinite,(lat,lon,radius))) or not -90<=lat<=90 or not -180<=lon<=180 or radius<=0:raise ValueError('Invalid origin/radius')
    digest=sha256(path)
    key=d.digest([digest,lat,lon,radius,'node-and-website-way-v1'])[:20]
    cache=d.ROOT/'data/geography'/('places-'+key+'.json')
    if use_cache and cache.exists():return json.loads(cache.read_text(encoding='utf-8'))
    manifest=path.parent/'extract.json'
    info=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {'source_url':str(path.relative_to(d.ROOT))}
    if info.get('sha256') and info['sha256']!=digest:raise ValueError('Extract manifest checksum mismatch')
    result=[];ways=[];needed=set();counts=Counter()
    def add(kind,identifier,tags,a,b,precision):
        miles=distance(lat,lon,a,b)
        if miles>radius:return
        website=canonical(tags.get('website') or tags.get('contact:website'))
        bucket=next((k+':'+tags[k] for k in PLACE_KEYS if tags.get(k)),'other')
        result.append({'external_id':kind+'/'+str(identifier),'name':tags['name'],'latitude':a,'longitude':b,
            'precision':precision,'website':website,'tags':tags,'bucket':bucket,'distance':miles})
    processor=osmium.FileProcessor(str(path),entities=osmium.osm.NODE|osmium.osm.WAY).with_filter(osmium.filter.KeyFilter('name'))
    for obj in processor:
        tags=dict(obj.tags)
        if not tags.get('name'):continue
        if obj.type_str()=='n':
            if not any(k in tags for k in (*PLACE_KEYS,'website','contact:website')):continue
            if obj.location.valid():add('node',obj.id,tags,obj.location.lat,obj.location.lon,'mapped_node')
        elif canonical(tags.get('website') or tags.get('contact:website')):
            refs=[n.ref for n in obj.nodes]
            ways.append((obj.id,tags,refs));needed.update(refs)
    coordinates={}
    if needed:
        processor=osmium.FileProcessor(str(path),entities=osmium.osm.NODE).with_filter(osmium.filter.IdFilter(needed))
        for obj in processor:
            if obj.location.valid():coordinates[obj.id]=(obj.location.lat,obj.location.lon)
    for identifier,tags,refs in ways:
        if not refs or any(ref not in coordinates for ref in refs):counts['ways_missing_nodes']+=1;continue
        points=[coordinates[ref] for ref in refs]
        a=(min(p[0] for p in points)+max(p[0] for p in points))/2
        b=(min(p[1] for p in points)+max(p[1] for p in points))/2
        add('way',identifier,tags,a,b,'bounding_box_center_not_entrance')
    evidence={'provider':'Geofabrik/OpenStreetMap','source_url':info['source_url'],'extract_path':str(path.relative_to(d.ROOT)),
        'sha256':digest,'downloaded_at':info.get('downloaded_at'),'last_modified':info.get('last_modified'),
        'attribution':ATTRIBUTION,'coverage':'Named mapped POI nodes plus named website-tagged ways; relations and website-less ways omitted',
        'website_assertion':'OSM website/contact:website tag; source identity/permission still requires inspection'}
    output={'origin':{'latitude':lat,'longitude':lon,'radius_miles':radius},'places':result,'evidence':evidence,
        'counts':{'nearby_places':len(result),'with_website':sum(bool(p['website']) for p in result),**counts},
        'categories':dict(Counter(p['bucket'] for p in result))}
    if use_cache:d.write(cache,output)
    return output


def persist(conn,result):
    changes=0
    for place in result['places']:
        changes+=conn.execute('''INSERT INTO discovered_places(provider,external_id,name,latitude,longitude,coordinate_precision,official_website,tags,provenance,discovered_at,last_checked_at)
            VALUES('OpenStreetMap',%s,%s,%s,%s,%s,%s,%s,%s,now(),now()) ON CONFLICT(provider,external_id) DO UPDATE SET
            name=excluded.name,latitude=excluded.latitude,longitude=excluded.longitude,coordinate_precision=excluded.coordinate_precision,
            official_website=excluded.official_website,tags=excluded.tags,provenance=excluded.provenance,last_checked_at=now()
            WHERE (discovered_places.name,discovered_places.latitude,discovered_places.longitude,discovered_places.coordinate_precision,
                discovered_places.official_website,discovered_places.tags,discovered_places.provenance)
            IS DISTINCT FROM (excluded.name,excluded.latitude,excluded.longitude,excluded.coordinate_precision,excluded.official_website,excluded.tags,excluded.provenance)''',
            (place['external_id'],place['name'],place['latitude'],place['longitude'],place['precision'],place['website'],d.Jsonb(place['tags']),d.Jsonb(result['evidence']))).rowcount
    return changes


def plan(conn,args,diagnostics):
    import dynamic_discovery as x
    from source_network import cached_frontier,diverse
    local=extract(d.ROOT/args.osm_extract,args.lat,args.lon,args.radius)
    diagnostics['local_geography']={**local['counts'],'categories':local['categories'],'place_material_changes':persist(conn,local)}
    source_rows=conn.execute('SELECT base_url,enabled FROM sources').fetchall()
    known={x.domain(r['base_url']) for r in source_rows}
    prior={r['canonical_url']:r for r in conn.execute('SELECT canonical_url,state,last_attempted_at,place_id,name,source_category,discovery_method,discovered_from FROM discovery_candidates').fetchall()}
    geographic=[{'url':p['website'],'name':p['name'],'category':p['bucket'],'method':'local_osm_extract_website',
        'evidence':{'osm_id':p['external_id'],'source_url':'https://www.openstreetmap.org/'+p['external_id'],'response':local['evidence'],'attribution':x.ATTRIBUTION},'place':p,'depth':0} for p in ordered(local['places'])]
    event_pool=x.event_first(conn);network=cached_frontier(conn)
    diagnostics.update(event_first_link_candidates=len(event_pool),publisher_network_links=len(network))
    pending=[]
    for row in prior.values():
        if row['last_attempted_at'] is None:
            place=None
            if row['place_id']:
                p=conn.execute('SELECT * FROM discovered_places WHERE id=%s',(row['place_id'],)).fetchone()
                place={'external_id':p['external_id'],'name':p['name'],'latitude':p['latitude'],'longitude':p['longitude'],'precision':p['coordinate_precision'],'website':p['official_website'],'tags':p['tags']}
            pending.append({'url':row['canonical_url'],'name':row['name'],'category':row['source_category'],'method':row['discovery_method'],'evidence':row['discovered_from'],'place':place,'depth':row['discovered_from'].get('depth',0)})
    queues=[deque(geographic),deque(diverse(pending+network+event_pool))];selected=[];hosts=set();urls=set()
    denied={x.domain(u) for u,r in prior.items() if r['state'] in ('disabled','failed')}
    while any(queues) and len(selected)<args.max_candidates:
        for queue in queues:
            if not queue or len(selected)>=args.max_candidates:continue
            candidate=queue.popleft();url=candidate['url'];host=x.domain(url)
            if host in known or host in denied or host in hosts or url in urls:continue
            if url in prior and prior[url]['last_attempted_at'] is not None:continue
            if any(host==h or host.endswith('.'+h) for h in ('facebook.com','instagram.com','youtube.com','twitter.com','x.com','linkedin.com')):continue
            selected.append(candidate);urls.add(url);hosts.add(host)
    return selected,local['evidence']
