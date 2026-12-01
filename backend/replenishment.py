"""One finite app-owned refresh job, persistent encounters, and conservative cooldowns."""
import asyncio
from datetime import date,datetime,timedelta,timezone
import json
import os
import subprocess
import sys
from uuid import UUID,uuid4
from typing import Literal
import event_db as d
from pydantic import BaseModel,ConfigDict,Field
from backend.map_view import validate_nearby


class Scope(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    q:str=Field('',max_length=200)
    category:str|None=Field(None,max_length=100)
    start:date|None=None
    end:date|None=None
    radius:float|None=Field(None,ge=0,le=1000)
    near_lat:float|None=Field(None,ge=-90,le=90)
    near_lon:float|None=Field(None,ge=-180,le=180)
    near_radius:float|None=Field(None,gt=0,le=1000)


class JobRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scope:Scope=Field(default_factory=Scope)
    trigger:Literal['manual','automatic']='manual'


class Encounters(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scope:Scope=Field(default_factory=Scope)
    keys:list[str]=Field(default_factory=list,max_length=50)


class Available(BaseModel):
    model_config=ConfigDict(extra='forbid')
    job_id:UUID
    scope:Scope=Field(default_factory=Scope)
    offset:int=Field(0,ge=0)
    limit:int=Field(12,ge=1,le=50)


def now():return datetime.now(timezone.utc)


def settings():
    cfg=json.loads((d.ROOT/'config/feed-discovery.json').read_text(encoding='utf-8'))
    if not (1<=cfg['unseen_threshold']<=25 and 1<=cfg['max_http_requests']<=40 and 1<=cfg['max_sources']<=6
        and 1<=cfg['dynamic_max_candidates']<=cfg['max_sources'] and 1<=cfg['max_details']<=8 and 1<=cfg['months']<=2
        and 30<=cfg['timeout_seconds']<=240 and 60<=cfg['manual_cooldown_seconds']<=cfg['automatic_cooldown_seconds']<=cfg['empty_automatic_cooldown_seconds']):
        raise RuntimeError('Invalid bounded discovery configuration')
    return cfg


def feed(conn,scope,preferences=None):
    from backend.app import filtered_groups
    validate_nearby(scope.near_lat,scope.near_lon,scope.near_radius)
    capacity=conn.execute('SELECT count(*) AS n FROM events').fetchone()['n']
    return filtered_groups(conn,'discover',scope.q,scope.category,scope.start,scope.end,scope.radius,0,max(1,capacity),
        'all','date',scope.near_lat,scope.near_lon,scope.near_radius,preferences=preferences)


def inventory(conn,scope):
    from backend.app import PROFILE
    items=feed(conn,scope)
    keys=[i['key'] for i in items['items']]
    seen=conn.execute('SELECT group_key FROM profile_experience_seen WHERE profile_id=%s AND group_key=ANY(%s::text[])',(PROFILE,keys)).fetchall()
    return {'eligible':len(keys),'encountered':len(seen),'unseen':len(keys)-len(seen)},items


def expire(conn):
    # A killed backend cannot leave the unique active slot locked forever. The refresh OS lock
    # still prevents a surviving old worker from overlapping a newly submitted worker.
    conn.execute("UPDATE feed_discovery_jobs SET status='failed',progress='Interrupted or timed out',error='Backend restart or deadline exceeded',finished_at=now() WHERE status IN ('queued','running') AND deadline_at<now()")


def cooldowns(latest,cfg,at=None):
    at=at or now()
    if not latest:return at,at
    manual=latest['created_at']+timedelta(seconds=cfg['manual_cooldown_seconds'])
    seconds=cfg['automatic_cooldown_seconds']
    if latest['status']=='completed' and not latest['result'].get('newly_eligible_count',0):seconds=cfg['empty_automatic_cooldown_seconds']
    return manual,latest['created_at']+timedelta(seconds=seconds)


def regional_latest(conn,scope):
    from backend.app import PROFILE,profile
    pref=profile(conn)['preferences'];radius=pref['radius'] if scope.radius is None else scope.radius
    return conn.execute('''SELECT * FROM feed_discovery_jobs WHERE profile_id=%s
        AND context->'preferences' @> %s::jsonb
        AND coalesce(context->'scope'->>'radius',context->'preferences'->>'radius')::double precision=%s
        ORDER BY created_at DESC LIMIT 1''',(PROFILE,d.Jsonb({'latitude':pref['latitude'],'longitude':pref['longitude']}),radius)).fetchone()


def status(scope):
    from backend.app import PROFILE
    cfg=settings()
    with d.connect() as conn:
        expire(conn)
        latest=regional_latest(conn,scope)
        active=conn.execute("SELECT * FROM feed_discovery_jobs WHERE status IN ('queued','running') ORDER BY created_at LIMIT 1").fetchone()
        counts,_=inventory(conn,scope)
        from source_routing import assess
        from backend.app import profile
        pref=profile(conn)['preferences'];coverage=assess(conn,pref['latitude'],pref['longitude'],pref['radius'] if scope.radius is None else scope.radius)
    manual,automatic=cooldowns(latest,cfg)
    job=active or latest
    if job:
        context=job['context'];origin=context.get('preferences',{})
        job={k:job[k] for k in ('id','trigger','status','progress','result','error','created_at','deadline_at','finished_at')}|{'scope':context['scope'],'origin_coordinates':{'latitude':origin.get('latitude'),'longitude':origin.get('longitude')}}
    return {'job':job,'inventory':counts,'source_coverage':coverage,'threshold':cfg['unseen_threshold'],
        'manual_allowed':not active and now()>=manual,'automatic_allowed':not active and now()>=automatic,
        'manual_available_at':manual,'automatic_available_at':automatic}


def prepare(request):
    from backend.app import PROFILE,profile,catalog
    from dynamic_discovery import domain
    cfg=settings()
    with d.connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(87213103)')
        expire(conn)
        active=conn.execute("SELECT id FROM feed_discovery_jobs WHERE status IN ('queued','running') LIMIT 1").fetchone()
        if active:return {'started':False,'reason':'already_running','job_id':str(active['id'])}
        latest=regional_latest(conn,request.scope)
        manual,automatic=cooldowns(latest,cfg)
        if now()<(manual if request.trigger=='manual' else automatic):return {'started':False,'reason':'cooldown'}
        counts,available=inventory(conn,request.scope)
        if request.trigger=='automatic' and (counts['eligible']==0 or counts['unseen']>cfg['unseen_threshold']):return {'started':False,'reason':'inventory_sufficient_or_empty_search'}
        preferences=profile(conn)['preferences']
        scores={}
        for item in available['items']:
            text=' '.join(str(item.get(k) or '') for k in ('title','description','category')).casefold()
            weight=1+3*bool(item['saved_event_id'])+sum(term.casefold() in text for term in preferences.get('interests',[]))
            for source in item['sources']:
                if source['enabled']:
                    url='https://'+domain(source['url']);scores[url]=scores.get(url,0)+weight
        scope=request.scope.model_dump(mode='json')
        scope.update(start=str(available['from_date']),end=str(available['to_date']),radius=available['radius'])
        context={'scope':scope,'preferences':preferences,'priority_sources':sorted(scores,key=lambda s:(-scores[s],s)),
            'before_eligible_keys':[i['key'] for i in available['items']],'before_catalog_keys':list(catalog(conn)),
            'before_event_ids':[str(r['id']) for r in conn.execute('SELECT id FROM events').fetchall()],
            'limits':cfg,'mode':os.environ.get('TTDN_DISCOVERY_MODE','live')}
        if context['mode'] not in ('live','offline'):raise RuntimeError('Invalid server discovery mode')
        job=uuid4()
        conn.execute("INSERT INTO feed_discovery_jobs(id,profile_id,trigger,status,context,deadline_at) VALUES(%s,%s,%s,'queued',%s,%s)",
            (job,PROFILE,request.trigger,d.Jsonb(context),now()+timedelta(seconds=cfg['timeout_seconds'])))
    return {'started':True,'job_id':str(job)}


def record_encounters(payload):
    from backend.app import PROFILE
    if any(len(k)!=32 or any(c not in '0123456789abcdef' for c in k) for k in payload.keys):raise ValueError('Invalid experience key')
    with d.connect() as conn:
        _,available=inventory(conn,payload.scope)
        valid={i['key'] for i in available['items']}
        for key in set(payload.keys)&valid:
            conn.execute('INSERT INTO profile_experience_seen(profile_id,group_key) VALUES(%s,%s) ON CONFLICT DO NOTHING',(PROFILE,key))


def available_items(payload):
    from backend.app import PROFILE
    with d.connect() as conn:
        job=conn.execute('SELECT result FROM feed_discovery_jobs WHERE id=%s AND profile_id=%s',(payload.job_id,PROFILE)).fetchone()
        keys=set((job or {}).get('result',{}).get('newly_eligible_keys',[]))
        current=feed(conn,payload.scope)
        items=[i for i in current['items'] if i['key'] in keys]
    page=items[payload.offset:payload.offset+payload.limit]
    return {'items':page,'total':len(items),'next_offset':payload.offset+len(page),'has_more':payload.offset+len(page)<len(items)}


def finish_failed(job,message,status='failed'):
    with d.connect() as conn:
        conn.execute("UPDATE feed_discovery_jobs SET status=%s,error=%s,progress=%s,finished_at=now() WHERE id=%s AND status IN ('queued','running')",(status,message,message,job))


class Manager:
    def __init__(self):self.task=None;self.process=None
    def launch(self,job):
        if self.task and not self.task.done():
            finish_failed(job,'Previous worker is still finishing; no overlapping job started');return
        self.task=asyncio.create_task(self.run(job))
    async def run(self,job):
        process=None
        try:
            directory=d.ROOT/'output/feed-discovery';directory.mkdir(exist_ok=True)
            with (directory/(str(job)+'.log')).open('w',encoding='utf-8') as log:
                process=subprocess.Popen([sys.executable,str(d.ROOT/'feed_discovery_worker.py'),'--job-id',str(job)],cwd=d.ROOT,
                    stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                self.process=process
                deadline=asyncio.get_running_loop().time()+settings()['timeout_seconds']
                while process.poll() is None:
                    if asyncio.get_running_loop().time()>=deadline:raise TimeoutError('Discovery time limit reached; committed work retained. Refresh available results.')
                    await asyncio.sleep(.25)
                if process.returncode:await asyncio.to_thread(finish_failed,job,'Discovery worker failed; see its local log. Committed work is retained.')
        except asyncio.CancelledError:
            if process and process.poll() is None:process.terminate();await asyncio.to_thread(process.wait,5)
            try:await asyncio.to_thread(finish_failed,job,'Backend stopped; discovery canceled. Committed work retained.','canceled')
            except Exception:pass
            raise
        except Exception as exc:
            if process and process.poll() is None:process.terminate();await asyncio.to_thread(process.wait,5)
            try:await asyncio.to_thread(finish_failed,job,str(exc).splitlines()[0])
            except Exception:pass
        finally:self.process=None
    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:await self.task
            except asyncio.CancelledError:pass
