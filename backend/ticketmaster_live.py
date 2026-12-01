"""On-demand, image-free Ticketmaster read model; no server content cache or writes."""
from collections import Counter,defaultdict
from datetime import date,datetime,time as day_time,timedelta,timezone
import json
import math
from pathlib import Path
import threading
import time
import event_db as d
from fastapi import APIRouter,HTTPException,Response
from pydantic import BaseModel,ConfigDict,Field,model_validator
import ticketmaster_feasibility as tm
from backend.map_view import validate_nearby
from refresh_entertainment import category as existing_category

router=APIRouter(prefix='/api/ticketmaster',tags=['optional live source'])
NO_STORE={'Cache-Control':'no-store, max-age=0','Pragma':'no-cache'}
DISPLAY_SECONDS=300  # Product display lifetime, not a Ticketmaster-mandated TTL.


def enabled(value):return str(value or '').strip().lower() in ('1','true','yes')


def feature_status():
    cfg=d.config()
    preview=enabled(cfg.get('TTDN_TICKETMASTER_DEV_PREVIEW')) and not enabled(cfg.get('TTDN_TICKETMASTER_ENABLED'))
    return {'available':preview,'public_enabled':False,'developer_preview':preview,
        'reason':None if preview else 'Live Ticketmaster listings are disabled pending usage and branding clarification.',
        'content_cache':'none','display_seconds':DISPLAY_SECONDS,'actions':{'save':False,'hide':False,'plan':False},
        'attribution':'Event data from Ticketmaster Discovery API'}


class Search(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    latitude:float|None=Field(None,ge=-90,le=90)
    longitude:float|None=Field(None,ge=-180,le=180)
    radius:float|None=Field(None,ge=0,le=1000)
    start:date|None=None
    end:date|None=None
    q:str=Field('',max_length=200)
    category:str|None=Field(None,max_length=100)
    classification:str=Field('',max_length=100)
    near_lat:float|None=Field(None,ge=-90,le=90)
    near_lon:float|None=Field(None,ge=-180,le=180)
    near_radius:float|None=Field(None,gt=0,le=1000)

    @model_validator(mode='after')
    def valid_scope(self):
        if (self.latitude is None)!=(self.longitude is None):raise ValueError('Supply both origin coordinates')
        if self.start and self.end and self.end<self.start:raise ValueError('End must not precede start')
        validate_nearby(self.near_lat,self.near_lon,self.near_radius)
        return self


def read_catalog():
    with d.connect() as conn:
        conn.read_only=True;conn.isolation_level=d.psycopg.IsolationLevel.REPEATABLE_READ
        server=conn.execute("SELECT current_setting('port') AS port,current_setting('data_directory') AS directory,current_setting('transaction_read_only') AS readonly").fetchone()
        if server['port']!='55432' or Path(server['directory']).resolve()!=(d.ROOT/'data/postgres').resolve() or server['readonly']!='on':raise RuntimeError('Read-only workspace database guard failed')
        return conn.execute('SELECT id,title,venue,address,city,latitude,longitude,start_date,end_date,starts_at,experience_type FROM events').fetchall()


def read_preferences():
    from backend.app import profile
    with d.connect() as conn:
        conn.read_only=True
        return profile(conn)['preferences']


def live_category(event):
    facets=event['categories']
    if 'Sports' in facets:return 'sports'
    return existing_category(' '.join([event['title'],*facets]))


def projection(event,record,checked_at):
    """Only fields needed by the app; source images/descriptions/raw links never leave here."""
    attraction_ids=tuple(sorted(str(a['id']) for a in (event.get('_embedded') or {}).get('attractions',[]) if a.get('id')))
    # Stable attraction + venue + exact headline supports repeated performances.
    # Without attraction/venue identity, retain the event ID rather than guess a series.
    group=(tm.normalized(record['title']),record['venue_id'],attraction_ids) if attraction_ids and record['venue_id'] else (record['id'],)
    record={**record,'state':((event.get('_embedded') or {}).get('venues') or [{}])[0].get('state',{}).get('stateCode'),'category':live_category(record),'group_key':group,'checked_at':checked_at.isoformat()}
    return record


def grouped(records,existing,checked_at):
    groups=defaultdict(list)
    for record in records:
        decision,matches=tm.match_catalog(record,existing)
        record.update(overlap=decision,matched_catalog_ids=matches);groups[record['group_key']].append(record)
    items=[]
    for key,rows in groups.items():
        rows.sort(key=lambda r:(r['starts_at'],r['id']));first=rows[0]
        decisions={r['overlap'] for r in rows};overlap='existing' if 'existing' in decisions else 'possible_overlap' if 'possible_overlap' in decisions else 'unmatched'
        def source(row):return {'publisher':'Ticketmaster','source_id':'ticketmaster','url':row['url'],'enabled':True,
            'method':'live_api','last_checked_at':checked_at.isoformat()}
        performances=[{'id':'ticketmaster:'+r['id'],'starts_at':r['starts_at'].isoformat(),'ends_at':None,
            'start_date':r['date'],'end_date':None,'all_day':False,'time_zone':r['time_zone'],'status':'listed',
            'eligible':True,'requires_review':False,'review_reasons':[],'last_verified_at':checked_at.isoformat(),
            'verification':'ticketmaster_publisher_venue_coordinates','sources':[source(r)]} for r in rows]
        items.append({'key':'ticketmaster:'+d.digest(key)[:32],'title':first['title'],'category':first['category'],
            'classifications':sorted({c for r in rows for c in r['categories']}),'venue':first['venue'],'city':first['city'],
            'address':first['address'],'state':first.get('state'),'description':None,'experience_type':'scheduled','distance':first['distance_miles'],
            'location_resolved':True,'latitude':first['latitude'],'longitude':first['longitude'],
            'coordinate_verification':'ticketmaster_publisher_venue_coordinates','image':None,'sources':[source(first)],
            'performances':performances,'saved_event_id':None,'hidden':False,'source_id':'ticketmaster','temporary':True,
            'catalog_overlap':overlap,'matched_catalog_ids':sorted({i for r in rows for i in r['matched_catalog_ids']}),
            'capabilities':{'save':False,'hide':False,'plan':False}})
    return sorted(items,key=lambda item:(item['performances'][0]['starts_at'],item['key']))


class LiveService:
    """One foreground search at a time. Only counters/cooldowns survive a request."""
    def __init__(self,max_requests=5):
        if not 1<=max_requests<=5:raise ValueError('Live search permits at most five provider requests')
        self.max_requests=max_requests;self.lock=threading.Lock();self.next_allowed=0.;self.client_factory=tm.AssessmentClient

    def search(self,scope):
        status=feature_status()
        if not status['available']:raise HTTPException(403,status['reason'],headers=NO_STORE)
        cfg=d.config();key=cfg.get('TICKETMASTER_API_KEY','').strip().strip('\"\'')
        if not key:raise HTTPException(503,'Ticketmaster access is unavailable.',headers=NO_STORE)
        preferences=read_preferences()
        lat,lon=preferences['latitude'],preferences['longitude']
        if scope.latitude is not None and (scope.latitude,scope.longitude)!=(lat,lon):
            raise HTTPException(409,'Your search location changed. Reload your profile before loading live listings.',headers=NO_STORE)
        radius=preferences['radius'] if scope.radius is None else scope.radius
        if not self.lock.acquire(blocking=False):raise HTTPException(429,'A live-source search is already running.',headers={**NO_STORE,'Retry-After':'60'})
        try:
            remaining=self.next_allowed-time.monotonic()
            if remaining>0:raise HTTPException(429,'Please wait before loading live listings again.',headers={**NO_STORE,'Retry-After':str(math.ceil(remaining))})
            self.next_allowed=time.monotonic()+60
            now=datetime.now(timezone.utc).replace(microsecond=0);zone=d.ZoneInfo('America/New_York')
            start=max(now,datetime.combine(scope.start,day_time.min,zone).astimezone(timezone.utc)) if scope.start else now
            end=min(datetime.combine(scope.end,day_time.max,zone).astimezone(timezone.utc),start+timedelta(days=90)) if scope.end else start+timedelta(days=90)
            if end<=start:raise HTTPException(422,'Choose upcoming dates for live listings.',headers=NO_STORE)
            if not all(math.isfinite(v) for v in (lat,lon,radius)) or not -90<=lat<=90 or not -180<=lon<=180 or not 0<=radius<=1000:raise HTTPException(503,'The search location is unavailable.',headers=NO_STORE)
            existing=read_catalog()
            # The API accepts integer miles only. A covering candidate envelope
            # avoids missing fractional-mile edge events; the exact requested
            # radius is still enforced below before any record reaches the UI.
            candidate_radius=math.ceil(radius)
            params={'geoPoint':tm.geohash(lat,lon),'radius':candidate_radius,'unit':'miles','countryCode':'US','size':100,
                'startDateTime':start.isoformat().replace('+00:00','Z'),'endDateTime':end.isoformat().replace('+00:00','Z'),
                'includeTBA':'no','includeTBD':'no','includeTest':'no','sort':'date,asc'}
            if scope.q.strip():params['keyword']=scope.q.strip()
            if scope.classification.strip():params['classificationName']=scope.classification.strip()
            client=self.client_factory(key,agent='ThingsToDoNearMe/phase3o (local read-only discovery)')
            records={};returned=set();reasons=Counter();total=None;pages=None;good_pages=0;issue=None;geographic_confirmed=0
            for page in range(self.max_requests):
                # size * page stays below Ticketmaster's 1,000-item deep-paging boundary.
                payload=client.page({**params,'page':page})
                if payload is None:
                    issue='Live listings could not be fully retrieved. Try again later.'
                    code=client.requests[-1].get('status') if client.requests else None
                    if code in (401,403):self.next_allowed=time.monotonic()+300
                    if code==429:self.next_allowed=time.monotonic()+3600
                    if good_pages==0:raise HTTPException(503,'Ticketmaster is unavailable. Please try again later.',headers=NO_STORE)
                    break
                good_pages+=1;total=payload['page'].get('totalElements');pages=payload['page'].get('totalPages')
                batch=(payload.get('_embedded') or {}).get('events') or []
                for event in batch:
                    if not isinstance(event,dict) or not event.get('id') or event['id'] in returned:continue
                    returned.add(event['id']);record=tm.interpreted(event,lat,lon,start,end,radius=radius)
                    if not record['url']:record['review_reasons'].append('official_event_link_unavailable')
                    if scope.near_lat is not None and record['latitude'] is not None and tm.distance(scope.near_lat,scope.near_lon,record['latitude'],record['longitude'])>scope.near_radius:record['review_reasons'].append('outside_selected_map_area')
                    if record['distance_miles'] is not None and record['distance_miles']<=radius and 'outside_selected_map_area' not in record['review_reasons']:geographic_confirmed+=1
                    if record['review_reasons']:reasons.update(record['review_reasons']);continue
                    record=projection(event,record,now)
                    if scope.q and scope.q.casefold() not in ' '.join(str(record.get(k) or '') for k in ('title','description','venue','city')).casefold():reasons['different_selected_keyword']+=1;continue
                    if scope.category and record['category']!=scope.category:reasons['different_selected_category']+=1;continue
                    records[record['id']]=record
                # Provider payloads exist only in this request's local variables;
                # no raw response/image reference is cached or archived.
                del payload
                if not batch or pages is None or page+1>=int(pages):break
                quota=client.requests[-1].get('quota',{}).get('Rate-Limit-Available')
                if quota is not None and quota<=1:issue='Stopped before exhausting the available API quota.';break
            items=grouped(list(records.values()),existing,now)
            # Same metadata ranker as the catalog, using explicit interests. No
            # persistent feedback/content writes; clear its memoized live text.
            from backend.recommendations import rank,terms
            try:items=rank(items,preferences.get('interests',[]),[])
            finally:terms.cache_clear()
            if not feature_status()['available']:raise HTTPException(403,'Live listings have been disabled.',headers=NO_STORE)
            result={'items':items,'total':len(items),'occurrences':len(records),'source_id':'ticketmaster',
                'attribution':status['attribution'],'developer_preview':status['developer_preview'],'temporary':True,'server_cache':'none',
                'fetched_at':now.isoformat(),'expires_at':(now+timedelta(seconds=DISPLAY_SECONDS)).isoformat(),
                'origin_coordinates':{'latitude':lat,'longitude':lon},'radius':radius,'from_date':start.isoformat(),'to_date':end.isoformat(),
                'api_candidate_radius':candidate_radius,
                'api_requests':len(client.requests),'api_reported_total':total,'events_received':len(returned),
                'coordinate_confirmed_within_radius':geographic_confirmed,
                'complete':pages is not None and good_pages>=int(pages),'notice':issue,
                'excluded_or_review_reasons':dict(reasons),'overlap_groups':dict(Counter(i['catalog_overlap'] for i in items)),
                'overlap_occurrences':dict(Counter(r['overlap'] for r in records.values())),
                'categories':dict(Counter(i['category'] for i in items)),
                'actions':{'save':False,'hide':False,'plan':False}}
            secrets=[v for k,v in cfg.items() if v and any(s in k.upper() for s in ('SECRET','PASSWORD','API_KEY','DATABASE_URL'))]+[key]
            result=tm.clean_output(result,secrets)
            if any(s in json.dumps(result) for s in secrets):raise HTTPException(503,'Live listings could not be safely displayed.',headers=NO_STORE)
            return result
        except HTTPException:raise
        except Exception:raise HTTPException(503,'Live listings are temporarily unavailable.',headers=NO_STORE) from None
        finally:self.lock.release()


service=LiveService()


@router.get('/status')
def status(response:Response):
    response.headers.update(NO_STORE)
    return feature_status()


@router.post('/search')
def search(scope:Search,response:Response):
    response.headers.update(NO_STORE)
    return service.search(scope)
