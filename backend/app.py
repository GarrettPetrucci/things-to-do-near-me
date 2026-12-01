"""Local-only FastAPI application; no ingestion or external HTTP at request time."""
from contextlib import asynccontextmanager
from datetime import date,datetime,timedelta,timezone
import hashlib
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit
from uuid import UUID
import event_db as d
from backend.map_view import distance_miles,validate_nearby,map_payload
from fastapi import FastAPI,HTTPException,Query,Request,BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel,Field,ConfigDict,field_validator
from backend import replenishment
import asyncio

PROFILE=UUID('00000000-0000-0000-0000-000000000001')
ORIGINS={'http://127.0.0.1:5173','http://localhost:5173','http://127.0.0.1:8010','http://localhost:8010'}


@asynccontextmanager
async def lifespan(app):
    with d.connect() as conn:d.migrate(conn)
    from backend import semantic
    with d.connect() as conn:initial_interests=profile(conn)['preferences'].get('interests',[])
    # Only user interests on startup; never implicitly embed additional events.
    task=asyncio.create_task(asyncio.to_thread(semantic.prepare_interests,initial_interests)) if initial_interests else None
    try:yield
    finally:
        await discovery_manager.close()
        if task:await task


app=FastAPI(title='Things to Do Near Me — local API',lifespan=lifespan)
from backend.ticketmaster_live import router as ticketmaster_router
app.include_router(ticketmaster_router)
from backend.onboarding import router as onboarding_router
app.include_router(onboarding_router)
discovery_manager=replenishment.Manager()


@app.middleware('http')
async def loopback_only(request:Request,call_next):
    if request.url.hostname not in ('127.0.0.1','localhost','::1'):
        return JSONResponse({'detail':'Localhost only'},status_code=403)
    origin=request.headers.get('origin')
    if origin and origin not in ORIGINS:return JSONResponse({'detail':'Origin denied'},status_code=403)
    if request.method in ('POST','PUT','PATCH','DELETE') and origin not in ORIGINS:
        return JSONResponse({'detail':'Local browser Origin required'},status_code=403)
    return await call_next(request)


@app.exception_handler(RuntimeError)
async def unavailable(request,exc):
    return JSONResponse({'detail':'Local database unavailable. Run python db_bootstrap.py start.'},status_code=503)


def profile(conn):
    return conn.execute('SELECT display_name,preferences FROM local_profiles WHERE id=%s',(PROFILE,)).fetchone()


def group_key(event,identity):
    if not identity:return hashlib.sha256(str(event['id']).encode()).hexdigest()[:32]
    external=identity['external_id']
    # Published Somerset recurrence URLs provide an explicit series path.
    if identity['base_url']=='https://visitsomersetnj.org' and re.search(r'/event/[^/]+/20\d\d-\d\d-\d\d/?$',external):
        external=re.sub(r'/20\d\d-\d\d-\d\d/?$','/',external)
    payload=[identity['base_url'],external,event['title'],event['venue'],event['address']]
    # Unknown venue/address cannot justify combining occurrences.
    if not event['venue'] or not event['address']:payload.append(str(event['id']))
    return hashlib.sha256(d.dump(payload).encode()).hexdigest()[:32]


def catalog(conn):
    rows=conn.execute('''SELECT e.*,
        (SELECT to_jsonb(im) FROM event_images im WHERE im.id=e.image_id) AS image_metadata,
        coalesce((SELECT jsonb_agg(jsonb_build_object('url',es.original_url,'publisher',s.publisher,'enabled',s.enabled,
           'method',es.collection_method,'last_checked_at',es.last_checked_at)) FROM event_sources es JOIN sources s ON s.id=es.source_id
           WHERE es.event_id=e.id),'[]'::jsonb) AS sources,
        (SELECT jsonb_build_object('base_url',s.base_url,'external_id',es.external_id) FROM event_sources es JOIN sources s ON s.id=es.source_id
          WHERE es.event_id=e.id ORDER BY s.enabled DESC,(es.collection_method='automated_connector') DESC,s.base_url,es.id LIMIT 1) AS identity
        FROM events e''').fetchall()
    groups={};now=datetime.now(timezone.utc)
    eligible_ids={r['id'] for r in conn.execute('''SELECT e.id FROM events e WHERE eligible_event(e,%s,30)
         AND EXISTS(SELECT 1 FROM event_sources es JOIN sources s ON s.id=es.source_id WHERE es.event_id=e.id AND s.enabled)''',(now,)).fetchall()}
    for row in rows:
        row['eligible']=row['id'] in eligible_ids
        key=group_key(row,row.pop('identity'))
        if key not in groups:groups[key]={'key':key,'events':[]}
        groups[key]['events'].append(row)
    for group in groups.values():
        group['events'].sort(key=lambda e:(e['starts_at'] or datetime.max.replace(tzinfo=timezone.utc),str(e['id'])))
    from experience_summaries import attach
    attach(conn,groups)
    return groups


def states(conn):return {r['group_key']:r for r in conn.execute('SELECT * FROM profile_event_state WHERE profile_id=%s',(PROFILE,)).fetchall()}


def serialize(group,rows,state,lat,lon):
    from event_images import public_image
    first=rows[0]
    distance=None
    if first['latitude'] is not None:
        distance=distance_miles(lat,lon,first['latitude'],first['longitude'])
    return {'key':group['key'],'title':first['title'],'category':first['category'],'venue':first['venue'],'city':first['city'],
        'address':first['address'],'description':first['description'],'experience_summary':first.get('experience_summary'),'summary_status':first.get('summary_status'),'summary_review':first.get('summary_review') or [],'summary_version':first.get('summary_version'),'summary_advisories':first.get('summary_advisories') or [],'experience_type':first['experience_type'],
        'distance':distance,'location_resolved':first['latitude'] is not None,
        'latitude':first['latitude'],'longitude':first['longitude'],
        'coordinate_verification':(first['coordinates_evidence'] or {}).get('verification'),
        'image':public_image(first.get('image_metadata')),
        'sources':first['sources'],'saved_event_id':state.get('saved_event_id'),'hidden':state.get('hidden',False),
        'performances':[{'id':e['id'],'starts_at':e['starts_at'],'ends_at':e['ends_at'],'start_date':e['start_date'],'end_date':e['end_date'],
            'all_day':e['all_day'],'time_zone':e['time_zone'],'status':e['status'],'eligible':e['eligible'],
            'requires_review':e['requires_review'],'review_reasons':e['review_reasons'],'last_verified_at':e['last_verified_at'],
            'verification':(e['coordinates_evidence'] or {}).get('verification'),'sources':e['sources']} for e in rows]}


def filtered_groups(conn,screen,q,category,start,end,radius,offset,limit,mode='all',sort='date',near_lat=None,near_lon=None,near_radius=None,preferences=None,*,unified=False):
    nearby=validate_nearby(near_lat,near_lon,near_radius)
    pref=preferences if preferences is not None else profile(conn)['preferences'];lat,lon=pref['latitude'],pref['longitude']
    radius=pref['radius'] if radius is None else radius
    start=start or datetime.now(d.ZoneInfo('America/New_York')).date();end=end or start+timedelta(days=365)
    if end<start:raise HTTPException(422,'End date must be on or after start date')
    state_map=states(conn);items=[];raw_count=0;unresolved=0
    categories=set()
    groups=catalog(conn)
    for group in groups.values():
        state=state_map.get(group['key'],{});rows=group['events']
        if screen=='saved':
            if not state.get('saved_event_id'):continue
        elif screen=='hidden':
            if not state.get('hidden'):continue
        else:
            if state.get('hidden'):continue
            rows=[e for e in rows if e['eligible'] and (e['start_date'] is None or e['start_date']<=end)
                  and (e['end_date'] or e['start_date'] or start)>=start]
            if not rows:continue
            item=serialize(group,rows,state,lat,lon)
            if q and q.casefold() not in (' '.join(str(item.get(k) or '') for k in ['title','description','venue','city'])).casefold():continue
            if category and item['category']!=category:continue
            if any(e['latitude'] is None for e in rows):unresolved+=1
            rows=[e for e in rows if e['latitude'] is not None and serialize(group,[e],state,lat,lon)['distance']<=radius]
            if nearby:rows=[e for e in rows if distance_miles(near_lat,near_lon,e['latitude'],e['longitude'])<=near_radius]
            if not rows:continue
            if rows[0]['category']:categories.add(rows[0]['category'])
        item=serialize(group,rows,state,lat,lon)
        if q and q.casefold() not in (' '.join(str(item.get(k) or '') for k in ['title','description','venue','city'])).casefold():continue
        if category and item['category']!=category:continue
        items.append(item);raw_count+=len(rows)
    items.sort(key=lambda item:(str(item['performances'][0]['starts_at'] or item['performances'][0]['start_date'] or ''),item['key']))
    ranking={'status':'not_requested','method':'unranked'}
    if unified and mode=='for_you':
        from backend.recommendations import VERSION,rank
        items=rank(items,pref.get('interests',[]),[],diversify_results=False)
        ranking={'status':'metadata_only','method':VERSION}
    elif screen=='discover' and mode=='for_you':
        from backend.semantic import rank_cached
        feedback=[]
        for key,state in state_map.items():
            if key not in groups or not (state.get('hidden') or state.get('saved_event_id')):continue
            rows=groups[key]['events']
            chosen=next((e for e in rows if e['id']==state.get('saved_event_id')),rows[0])
            feedback.append({**serialize(groups[key],[chosen],state,lat,lon),
                'saved':bool(state.get('saved_event_id')),'hidden':state.get('hidden',False)})
        items,ranking=rank_cached(conn,items,pref.get('interests',[]),feedback)
    elif sort=='distance':items.sort(key=lambda i:(i['distance'] if i['distance'] is not None else float('inf'),i['key']))
    elif sort=='title':items.sort(key=lambda i:(i['title'].casefold(),i['key']))
    page=items if unified else items[offset:offset+limit]
    return {'items':page,'total':len(items),'occurrences':raw_count,'offset':offset,'limit':len(items) if unified else limit,'next_offset':offset+len(page),
            'has_more':not unified and offset+limit<len(items),'unresolved_groups':unresolved,'categories':sorted(categories),
            'origin':pref['location'],'origin_coordinates':{'latitude':lat,'longitude':lon},'radius':radius,'nearby':nearby,'from_date':start,'to_date':end,'mode':mode,
            'ranking_method':ranking['method'],'semantic_status':ranking}


@app.get('/api/health')
def health():
    with d.connect() as conn:conn.execute('SELECT 1')
    return {'status':'ok','catalog':'PostgreSQL'}


@app.post('/api/discovery/status')
def discovery_status(scope:replenishment.Scope):
    return replenishment.status(scope)


@app.post('/api/discovery/jobs')
async def discovery_start(payload:replenishment.JobRequest):
    outcome=await asyncio.to_thread(replenishment.prepare,payload)
    if outcome['started']:discovery_manager.launch(UUID(outcome['job_id']))
    return {**outcome,**await asyncio.to_thread(replenishment.status,payload.scope)}


@app.post('/api/discovery/encounters')
async def discovery_encounters(payload:replenishment.Encounters):
    try:await asyncio.to_thread(replenishment.record_encounters,payload)
    except ValueError as exc:raise HTTPException(422,str(exc))
    outcome=await asyncio.to_thread(replenishment.prepare,replenishment.JobRequest(scope=payload.scope,trigger='automatic'))
    if outcome['started']:discovery_manager.launch(UUID(outcome['job_id']))
    return {**outcome,**await asyncio.to_thread(replenishment.status,payload.scope)}


@app.post('/api/discovery/available')
def discovery_available(payload:replenishment.Available):
    return replenishment.available_items(payload)


@app.get('/api/profile')
def get_profile():
    with d.connect() as conn:return profile(conn)


class Preferences(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    location:str=Field(min_length=1,max_length=150)
    latitude:float=Field(ge=-90,le=90)
    longitude:float=Field(ge=-180,le=180)
    radius:float=Field(ge=0,le=1000)
    interests:list[str]=Field(default_factory=list)
    location_resolution_id:str|None=Field(None,max_length=80)
    location_confirmed:bool=False
    manual_location_confirmed:bool=False
    location_provenance:dict|None=None  # Accepted on round-trip; authoritative value is server-controlled.

    @field_validator('interests')
    @classmethod
    def normalize_interests(cls,values):
        result=[];seen=set()
        for value in values:
            value=' '.join(unicodedata.normalize('NFKC',value).split())
            if not value or len(value)>120:raise ValueError('Each interest must contain 1–120 characters after trimming whitespace')
            key=value.casefold()
            if key not in seen:result.append(value);seen.add(key)
        return result


@app.put('/api/profile')
def update_profile(pref:Preferences,background_tasks:BackgroundTasks):
    with d.connect() as conn:
        old=profile(conn)['preferences'];previous=old.get('interests',[])
        values=pref.model_dump(exclude={'location_confirmed','manual_location_confirmed','location_provenance'})
        changed=any(old.get(k)!=values[k] for k in ('location','latitude','longitude'))
        if changed:
            if pref.location_resolution_id and pref.location_confirmed:
                import location_resolution
                try:provenance=location_resolution.verify(pref.location_resolution_id,pref.location,pref.latitude,pref.longitude)
                except ValueError as exc:raise HTTPException(422,str(exc)) from None
            elif pref.manual_location_confirmed:
                provenance={'verification':'user_confirmed_coordinates_not_independently_geocoded','region_codes':[],
                    'precision':'User-supplied search origin; not evidence for any event location'}
                values['location_resolution_id']=None
            else:raise HTTPException(422,'Resolve and confirm the location, or explicitly confirm manual coordinates. A label change alone is not a verified location.')
            values['location_provenance']=provenance
        elif old.get('location_provenance'):values['location_provenance']=old['location_provenance']
        conn.execute('UPDATE local_profiles SET preferences=%s,updated_at=now() WHERE id=%s',(d.Jsonb(values),PROFILE))
        result=profile(conn)
    from backend import semantic
    if semantic.interests(previous)!=semantic.interests(pref.interests):
        background_tasks.add_task(semantic.prepare_interests,pref.interests)
    return result


class LocationQuery(BaseModel):
    model_config=ConfigDict(extra='forbid')
    query:str=Field(min_length=2,max_length=120)


@app.post('/api/locations/resolve')
def resolve_location(payload:LocationQuery):
    import location_resolution
    try:return location_resolution.lookup(payload.query)
    except ValueError as exc:raise HTTPException(503,str(exc)) from None


@app.get('/api/sources/coverage')
def source_coverage(radius:float|None=Query(None,ge=0,le=1000)):
    from source_routing import assess
    with d.connect() as conn:
        pref=profile(conn)['preferences']
        return assess(conn,pref['latitude'],pref['longitude'],pref['radius'] if radius is None else radius)


@app.get('/api/events')
def feed(screen:str='discover',q:str=Query('',max_length=200),category:str|None=None,
         start:date|None=None,end:date|None=None,radius:float|None=Query(None,ge=0,le=1000),
         offset:int=Query(0,ge=0),limit:int=Query(12,ge=1,le=50),mode:str='all',sort:str='date',
         near_lat:float|None=Query(None,ge=-90,le=90),near_lon:float|None=Query(None,ge=-180,le=180),near_radius:float|None=Query(None,gt=0,le=1000),
         unified:bool=False):
    if screen not in ('discover','saved','hidden'):raise HTTPException(422,'Invalid screen')
    if mode not in ('all','for_you') or sort not in ('date','distance','title'):raise HTTPException(422,'Invalid browsing mode or sort')
    if unified and (screen!='discover' or offset):raise HTTPException(422,'Unified inventory is only available for the Discover list')
    with d.connect() as conn:return filtered_groups(conn,screen,q,category,start,end,radius,offset,limit,mode,sort,near_lat,near_lon,near_radius,unified=unified)


@app.get('/api/map-events')
def map_events(q:str=Query('',max_length=200),category:str|None=None,start:date|None=None,end:date|None=None,
    radius:float|None=Query(None,ge=0,le=1000),mode:str='all',sort:str='date',
    near_lat:float|None=Query(None,ge=-90,le=90),near_lon:float|None=Query(None,ge=-180,le=180),near_radius:float|None=Query(None,gt=0,le=1000)):
    if mode not in ('all','for_you') or sort not in ('date','distance','title'):raise HTTPException(422,'Invalid browsing mode or sort')
    with d.connect() as conn:
        # Complete qualified inventory, not only whichever list page the user has loaded.
        feed=filtered_groups(conn,'discover',q,category,start,end,radius,0,2147483647,mode,sort,near_lat,near_lon,near_radius)
        return map_payload(feed)


@app.get('/api/events/{key}')
def details(key:str):
    with d.connect() as conn:
        group=catalog(conn).get(key)
        if not group:raise HTTPException(404,'Event not found')
        pref=profile(conn)['preferences'];state=states(conn).get(key,{})
        return serialize(group,group['events'],state,pref['latitude'],pref['longitude'])


class Action(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:str
    event_id:UUID|None=None


@app.post('/api/events/{key}/actions')
def act(key:str,payload:Action):
    if payload.action not in ('save','unsave','hide','restore'):raise HTTPException(422,'Unknown action')
    with d.connect() as conn:
        group=catalog(conn).get(key)
        if not group:raise HTTPException(404,'Event not found')
        chosen=payload.event_id
        if payload.action=='save' and chosen is None:raise HTTPException(422,'Choose a performance to save')
        if chosen and chosen not in {e['id'] for e in group['events']}:raise HTTPException(422,'Performance is not part of this event')
        conn.execute('INSERT INTO profile_event_state(profile_id,group_key) VALUES(%s,%s) ON CONFLICT DO NOTHING',(PROFILE,key))
        state=conn.execute('SELECT * FROM profile_event_state WHERE profile_id=%s AND group_key=%s FOR UPDATE',(PROFILE,key)).fetchone()
        changed=False;reverse=None
        if payload.action in ('save','unsave'):
            desired=chosen if payload.action=='save' else None
            changed=state['saved_event_id']!=desired
            if changed:conn.execute('UPDATE profile_event_state SET saved_event_id=%s,updated_at=now() WHERE profile_id=%s AND group_key=%s',(desired,PROFILE,key))
        else:
            hidden=payload.action=='hide';changed=state['hidden']!=hidden
            if changed:
                conn.execute('UPDATE profile_event_state SET hidden=%s,updated_at=now() WHERE profile_id=%s AND group_key=%s',(hidden,PROFILE,key))
                if not hidden:
                    last=conn.execute("SELECT id FROM profile_interactions WHERE profile_id=%s AND group_key=%s AND action='hide' ORDER BY id DESC LIMIT 1",(PROFILE,key)).fetchone()
                    reverse=last['id'] if last else None
        interaction=None
        if changed:
            interaction=conn.execute('INSERT INTO profile_interactions(profile_id,group_key,event_id,action,reverses_id) VALUES(%s,%s,%s,%s,%s) RETURNING id',(PROFILE,key,chosen,payload.action,reverse)).fetchone()['id']
        return {'changed':changed,'interaction_id':interaction,**states(conn)[key]}


from backend.plans import router as plans_router
app.include_router(plans_router)
