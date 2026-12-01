"""Geographic planner for the existing dynamic discovery executor, not another crawler."""
import json
import event_db as d
import dynamic_discovery as x
import local_osm


def dataset(region_codes):
    configured=json.loads((d.ROOT/'config/geographic-datasets.json').read_text(encoding='utf-8'))
    for item in configured['datasets']:
        path=(d.ROOT/item['path']).resolve()
        if set(region_codes)&set(item['region_codes']) and path.is_relative_to(d.ROOT) and path.is_file():
            return {**item,'available':True,'coverage':'Limited to the configured regional extract. The search circle may extend beyond it.'}
    return {'available':False,'requested_regions':region_codes,
        'reason':'No verified matching local regional extract. Existing state data is not assumed to cover another state.',
        'automatic_download':False}


def plan(conn,client,args,diagnostics):
    regions=getattr(args,'region_codes',[]) or []
    chosen=dataset(regions);diagnostics['geographic_dataset']=chosen
    locations=[];meta=None
    if chosen['available']:
        try:
            local=local_osm.extract(d.ROOT/chosen['path'],args.lat,args.lon,args.radius)
            locations=local['places'];meta=local['evidence']
            diagnostics['local_geography']={'places':len(locations),'source':chosen['path'],'network_requests':0}
        except (ImportError,ValueError,RuntimeError,OSError) as exc:
            diagnostics['geographic_blocker']=f'{exc}. Using local event publisher links.'
    else:
        diagnostics['geographic_blocker']=chosen['reason']+' Using local event publisher links.'
    known={x.domain(r['base_url']) for r in conn.execute('SELECT base_url FROM sources').fetchall()}
    prior=conn.execute('SELECT canonical_url,state,last_attempted_at FROM discovery_candidates').fetchall()
    held={x.domain(r['canonical_url']) for r in prior if r['state'] in ('disabled','failed')}
    attempted={x.domain(r['canonical_url']) for r in prior if r['last_attempted_at'] is not None}
    # Restrict observations before deduplicating organizer URLs across events.
    urls={r['original_url'] for r in conn.execute('''SELECT es.original_url,e.latitude,e.longitude FROM event_sources es
        JOIN events e ON e.id=es.event_id WHERE e.latitude IS NOT NULL AND e.longitude IS NOT NULL
        AND e.coordinates_evidence IS NOT NULL''').fetchall()
        if x.distance(args.lat,args.lon,r['latitude'],r['longitude'])<=args.radius}
    pool=x.event_first(conn,event_urls=urls) if urls else []
    diagnostics['event_first_local_links']=len(pool)
    for place in local_osm.ordered(locations):
        pool.append({'url':place['website'],'name':place['name'],'category':place['bucket'],
            'method':'location_selected_geographic_website','place':place,'depth':0,
            'evidence':{'osm_id':place['external_id'],'source_url':'https://www.openstreetmap.org/'+place['external_id'],
                'response':meta,'attribution':x.ATTRIBUTION,'selected_origin':{'latitude':args.lat,'longitude':args.lon,'radius':args.radius}}})
    selected=[];hosts=set();excluded=[]
    from source_onboarding import allowed_url
    for candidate in pool:
        host=x.domain(candidate['url'])
        reason='known_source' if host in known else 'access_or_approval_hold' if host in held else 'previously_attempted' if host in attempted else None
        if reason:
            excluded.append({'url':candidate['url'],'reason':reason});continue
        if host in hosts:continue
        try:allowed_url(candidate['url'])
        except ValueError:continue
        selected.append(candidate);hosts.add(host)
        if len(selected)>=args.max_candidates:break
    diagnostics['geographic_source_candidates']={'available':len(pool),'selected':len(selected),'excluded':excluded,
        'limitation':'Map/website association is a source lead, never proof of an event or its on-site location.'}
    return selected,meta
