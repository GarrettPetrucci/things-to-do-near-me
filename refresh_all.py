"""Explicit, finite local refresh coordinator. No service startup or discovery by default."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta,date
import json
import os
from pathlib import Path
import sys
import uuid
import event_db as d
import dynamic_discovery as discovery
import refresh_entertainment as entertainment

ALLOWED={'public_robots_allowed_no_linked_terms_found','robots_and_linked_terms_checked_no_prohibition_found'}
LOCK=d.ROOT/'data/refresh-all.lock'


class Overlap(RuntimeError):pass


@contextmanager
def single_run(path=LOCK):
    path.parent.mkdir(parents=True,exist_ok=True)
    handle=path.open('a+b')
    if handle.tell()==0:handle.write(b'0');handle.flush()
    handle.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise Overlap('Another refresh_all process holds the workspace lock') from None
        else:
            import fcntl
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:raise Overlap('Another refresh_all process holds the workspace lock') from None
        try:yield
        finally:
            handle.seek(0)
            if os.name=='nt':msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(handle,fcntl.LOCK_UN)
    finally:handle.close()


def now():return datetime.now(timezone.utc)


def source_plan(conn):
    configured=json.loads(entertainment.CONFIG.read_text(encoding='utf-8'))['sources']
    registry=conn.execute('SELECT * FROM sources ORDER BY id').fetchall()
    plan=[];skipped=[]
    for source in registry:
        cfg=next((s for s in configured if 'https://'+s['publisher']==source['base_url']),None)
        if not source['enabled'] or source['metadata'].get('quality_hold'):
            skipped.append({'source':source['base_url'],'reason':'disabled_or_quality_hold'});continue
        if cfg:
            if not cfg['enabled'] or cfg['connector'] not in ('mayo','somerset'):
                skipped.append({'source':source['base_url'],'reason':'configuration_disabled_or_unsupported'});continue
            plan.append({'source':source,'kind':'entertainment','config':cfg});continue
        if source['metadata'].get('connector')=='local_public_calendar' and source['metadata'].get('approved_preview'):
            candidate=conn.execute("SELECT * FROM discovery_candidates WHERE source_id=%s AND canonical_url=%s AND state='active'",
                (source['id'],source['metadata'].get('calendar_url'))).fetchone()
            if candidate and candidate['permission_status'] in ALLOWED:
                plan.append({'source':source,'kind':'onboarded','candidate':{'url':candidate['canonical_url'],
                    'name':candidate['name'],'category':candidate['source_category'],'method':'explicit_local_url',
                    'evidence':candidate['discovered_from'],'place':None,
                    'scoped_event_cards':source['metadata'].get('scoped_event_cards',False)}})
                continue
        candidate=conn.execute('''SELECT * FROM discovery_candidates WHERE source_id=%s AND state='active'
            ORDER BY last_successful_at DESC NULLS LAST,id LIMIT 1''',(source['id'],)).fetchone()
        if source['metadata'].get('connector')=='dynamic_structured' and candidate and candidate['permission_status'] in ALLOWED:
            place=None
            if candidate['place_id']:
                saved=conn.execute('SELECT * FROM discovered_places WHERE id=%s',(candidate['place_id'],)).fetchone()
                place={'external_id':saved['external_id'],'name':saved['name'],'latitude':saved['latitude'],'longitude':saved['longitude'],
                    'precision':saved['coordinate_precision'],'website':saved['official_website'],'tags':saved['tags']}
            plan.append({'source':source,'kind':'dynamic','candidate':{'url':candidate['canonical_url'],
                'name':candidate['name'],'category':candidate['source_category'],'method':candidate['discovery_method'],
                'evidence':candidate['discovered_from'],'place':place}})
        else:skipped.append({'source':source['base_url'],'reason':'no_enabled_permitted_repeatable_connector'})
    return plan,skipped


def protected_urls(conn):
    # This phase explicitly excludes the 21 unresolved V2 records; do not run their one-off repair.
    ids=json.loads((d.ROOT/'config/refresh.json').read_text(encoding='utf-8'))['excluded_event_ids']
    return {discovery.canonical(r['original_url']).rstrip('/') for r in conn.execute(
        'SELECT original_url FROM event_sources WHERE event_id=ANY(%s::uuid[])',(ids,)).fetchall()}


def ingest(conn,rows,run_id,source,protected,*,update_images=True,best_effort_images=False):
    counts=Counter();errors=[];seen=set()
    for row in rows:
        counts['processed']+=1
        url=discovery.canonical(row.get('source_url'))
        if url and url.rstrip('/') in protected:
            counts['excluded_existing_review']+=1;continue
        try:
            with conn.transaction():
                normalized=d.normalize(row,d.Evidence());facts=normalized['facts']
                if normalized['base_url']!=source['base_url']:raise ValueError('Unregistered publisher outside the selected source; retained for manual review')
                if source['metadata'].get('quality_hold'):raise ValueError('Source quality hold')
                if (normalized['external_id'],normalized['occurrence_key']) in seen:
                    counts['duplicate_inputs']+=1;continue
                seen.add((normalized['external_id'],normalized['occurrence_key']))
                known=conn.execute('''SELECT es.event_id FROM event_sources es WHERE source_id=%s AND external_id=%s AND occurrence_key=%s''',
                    (source['id'],normalized['external_id'],normalized['occurrence_key'])).fetchone()
                if row.get('prose_evidence') and facts['requires_review'] and not known:
                    counts['prose_pending_review']+=1
                    errors.append({'event':row.get('name'),'reasons':facts['review_reasons']})
                    continue
                if facts['experience_type']=='ongoing':past=facts['end_date'] and date.fromisoformat(facts['end_date'])<now().date()
                elif facts['experience_type']=='limited_time':past=date.fromisoformat(facts['end_date'])<now().astimezone(d.ZoneInfo(facts['time_zone'])).date()
                elif facts['all_day']:past=date.fromisoformat(facts['end_date'] or facts['start_date'])<now().astimezone(d.ZoneInfo(facts['time_zone'])).date()
                else:past=d.timestamp(facts['ends_at'] or facts['starts_at']) is not None and d.timestamp(facts['ends_at'] or facts['starts_at'])<=now()
                # Existing cancellations/date corrections are updates even when no longer upcoming.
                if not known and (past or facts['status']=='canceled'):
                    counts['rejected']+=1;counts['past_or_canceled_new']+=1;continue
                outcome,eid,duplicate=d.upsert(conn,normalized,run_id,update_images=update_images and not best_effort_images);counts[outcome]+=1
                if best_effort_images:
                    try:
                        with conn.transaction():
                            from event_images import store
                            store(conn,eid,row)
                    except (ValueError,TypeError,KeyError,d.psycopg.Error):counts['image_metadata_review']+=1
                if duplicate:counts['canonical_matches']+=1
                current=conn.execute('SELECT latitude,requires_review FROM events WHERE id=%s',(eid,)).fetchone()
                if current['latitude'] is None:counts['location_review']+=1
                if current['requires_review']:counts['schedule_or_quality_review']+=1
        except (ValueError,KeyError,TypeError,d.psycopg.Error) as exc:
            counts['rejected']+=1;errors.append({'event':row.get('name'),'error':type(exc).__name__+': '+str(exc).splitlines()[0]})
    return counts,errors


def refresh_source(conn,item,collect,protected,offline=False):
    source=item['source'];started=now()
    with conn.transaction():
        run=d.new_run(conn,'refresh_all:'+source['base_url'])
        conn.execute('UPDATE ingestion_runs SET source_id=%s WHERE id=%s',(source['id'],run))
        conn.execute('UPDATE sources SET last_attempted_refresh=%s WHERE id=%s',(started,source['id']))
    try:
        rows,issues=collect(item)
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(87213102)')
            counts,errors=ingest(conn,rows,run,source,protected,best_effort_images=item['kind']=='onboarded')
            counts['rejected']+=len(issues);counts['processed']+=len(issues)
            errors=list(issues)+errors
            d.finish_run(conn,run,counts,errors)
            status='success' if rows else 'no_records'
            result={'source':source['base_url'],'connector':item['kind'],'mode':'cached' if offline else 'online_with_cache','run_id':str(run),'status':status,
                'started_at':started.isoformat(),'completed_at':now().isoformat(),'counts':dict(counts),'errors':errors}
            conn.execute('''UPDATE sources SET last_successful_refresh=CASE WHEN %s THEN %s ELSE last_successful_refresh END,
                collection_statistics=%s WHERE id=%s''',(bool(rows),now(),d.Jsonb(result),source['id']))
    except Exception as exc:
        result={'source':source['base_url'],'connector':item['kind'],'mode':'cached' if offline else 'online_with_cache','run_id':str(run),'status':'failed',
            'started_at':started.isoformat(),'completed_at':now().isoformat(),'counts':{},'errors':[type(exc).__name__+': '+str(exc).splitlines()[0]]}
        with conn.transaction():
            conn.execute("UPDATE ingestion_runs SET status='failed',finished_at=now(),errors=%s WHERE id=%s",(d.Jsonb(result['errors']),run))
            conn.execute('UPDATE sources SET collection_statistics=%s WHERE id=%s',(d.Jsonb(result),source['id']))
    result['last_successful_refresh']=conn.execute('SELECT last_successful_refresh FROM sources WHERE id=%s',(source['id'],)).fetchone()['last_successful_refresh']
    if result['last_successful_refresh']:result['last_successful_refresh']=result['last_successful_refresh'].isoformat()
    return result


def run_pipeline(conn,offline=False,collector=None,limits=None,priority_sources=None,progress=None,preferences=None,radius=None,
                 allow_prose_inference=False):
    server=conn.execute("SELECT current_setting('port')::int AS port,current_setting('data_directory') AS directory,current_database() AS database").fetchone()
    if server['port']!=55432 or Path(server['directory']).resolve()!=(d.ROOT/'data/postgres').resolve():
        raise RuntimeError('Refusing refresh outside the workspace PostgreSQL cluster on port 55432')
    settings=json.loads((d.ROOT/'config/refresh.json').read_text(encoding='utf-8'))
    if limits:settings.update({k:limits[k] for k in ('max_http_requests','dynamic_max_candidates')})
    budget=settings['max_http_requests']
    if not 1<=budget<=80 or not 1<=settings['dynamic_max_candidates']<=40:raise ValueError('Refresh limits must remain within 80 requests / 40 dynamic sources')
    d.migrate(conn);plan,skipped=source_plan(conn);protected=protected_urls(conn)
    if preferences is None:
        from backend.app import profile
        preferences=profile(conn)['preferences']
    from source_routing import filter_plan
    plan,geographic_skips,routing=filter_plan(conn,plan,preferences,radius)
    skipped.extend(geographic_skips);conn.commit()
    static=entertainment.Client(offline);dynamic=discovery.Client(budget,offline=offline)
    from source_onboarding import PublicClient,refresh_records
    onboarding=PublicClient(budget,offline=offline)
    from unstructured_events import ExtractionSession
    prose_session=ExtractionSession(requests=allow_prose_inference and not offline,max_calls=4)
    deadline=__import__('time').monotonic()+limits['timeout_seconds'] if limits else None
    def within_budget():
        if deadline and __import__('time').monotonic()>=deadline:raise RuntimeError('App discovery deadline reached')
        if len(static.requests)+len(dynamic.log)+len(onboarding.log)>=budget:raise RuntimeError('Shared refresh HTTP budget exhausted')
    original_raw=static.raw
    def bounded_raw(url):
        within_budget()
        return original_raw(url)
    static.raw=bounded_raw
    dynamic_raw=dynamic.raw
    def bounded_dynamic_raw(*args,**kwargs):
        within_budget();return dynamic_raw(*args,**kwargs)
    dynamic.raw=bounded_dynamic_raw
    onboarding_raw=onboarding.raw
    def bounded_onboarding_raw(*args,**kwargs):
        within_budget();return onboarding_raw(*args,**kwargs)
    onboarding.raw=bounded_onboarding_raw
    def collect(item):
        within_budget()
        if item['kind']=='entertainment':
            config=dict(item['config'])
            if limits:
                if 'max_details' in config:config['max_details']=min(config['max_details'],limits['max_details'])
                if 'months' in config:config['months']=min(config['months'],limits['months'])
            rows,issues=entertainment.collect(config,static)
            for row in rows:
                if item['config']['connector']=='somerset' and row.get('experience_type')=='scheduled':row['occurrence_key']=row['starts_at']
            return rows,issues
        if item['kind']=='onboarded':
            onboarding.budget=budget-len(static.requests)-len(dynamic.log)
            onboarding.prose_session=prose_session if item['source']['metadata'].get('unstructured_extraction') else None
            return refresh_records(onboarding,item['candidate'])
        dynamic.budget=budget-len(static.requests)-len(onboarding.log)
        rows,permission,issues,pages=discovery.inspect_candidate(dynamic,item['candidate'])
        return rows,issues
    results=[];dynamic_count=0
    # Static connectors first so their existing 40-request client cannot exceed the shared limit.
    plan.sort(key=lambda i:i['kind']!='entertainment')
    if priority_sources:
        priority={url:index for index,url in enumerate(priority_sources)}
        plan.sort(key=lambda i:(priority.get(i['source']['base_url'],len(priority)),i['kind']!='entertainment',i['source']['base_url']))
    if limits:
        skipped.extend({'source':i['source']['base_url'],'reason':'app_source_budget'} for i in plan[limits['max_sources']:])
        plan=plan[:limits['max_sources']]
    parent=d.new_run(conn,'refresh_all',{'offline':offline});conn.commit()
    for item in plan:
        if progress:progress('Checking '+item['source']['base_url'])
        if item['kind'] in ('dynamic','onboarded'):
            dynamic_count+=1
            if dynamic_count>settings['dynamic_max_candidates']:
                skipped.append({'source':item['source']['base_url'],'reason':'dynamic_source_budget'});continue
        results.append(refresh_source(conn,item,collector or collect,protected,offline=offline));conn.commit()
    totals=Counter()
    for result in results:totals.update(result['counts'])
    with conn.transaction():
        d.finish_run(conn,parent,totals,[r for r in results if r['status']=='failed'])
        if any(r['status']=='failed' for r in results):conn.execute("UPDATE ingestion_runs SET status='failed' WHERE id=%s",(parent,))
    return {'status':'partial_failure' if any(r['status']=='failed' for r in results) else 'success',
        'database_run_id':str(parent),'offline':offline,'sources':results,'skipped_sources':skipped,
        'counts':dict(totals),'network_requests':len(static.requests)+len(dynamic.log)+len(onboarding.log),'discovery_invoked':False,'geographic_routing':routing,
        'candidate_registry_states':{r['state']:r['n'] for r in conn.execute('SELECT state,count(*) AS n FROM discovery_candidates GROUP BY state').fetchall()}}


def save_report(report,latest=True):
    directory=d.ROOT/'output/refresh-runs';directory.mkdir(parents=True,exist_ok=True)
    d.write(directory/(report['run_id']+'.json'),report)
    if not latest:return
    target=d.ROOT/'output/refresh-all-latest.json';temporary=target.with_suffix('.tmp')
    d.write(temporary,report);temporary.replace(target)
    lines=['# Local refresh summary','',f"Status: **{report['status']}**",'',
        f"Started: {report['started_at']}",f"Completed: {report['completed_at']}",'',
        f"Routine HTTP requests: {report.get('network_requests',0)}",'',
        '| Source | Result | New | Updated | Unchanged | Rejected | Location review | Last success |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |']
    for r in report.get('sources',[]):
        c=r['counts'];lines.append('| '+r['source']+' | '+r['status']+' | '+' | '.join(str(c.get(k,0)) for k in ('new','updated','unchanged','rejected','location_review'))+' | '+str(r['last_successful_refresh'])+' |')
        if r['errors']:lines.extend(['',r['source']+': '+json.dumps(r['errors'],default=str,ensure_ascii=True)])
    if report.get('error'):lines.extend(['',report['error']])
    if report.get('discovery_invoked'):lines.extend(['','Optional registry-only discovery: '+json.dumps(report.get('discovery',{}))])
    if report.get('discovery_error'):lines.extend(['','Optional discovery failed: '+report['discovery_error']])
    lines.extend(['','Skipped sources: '+json.dumps(report.get('skipped_sources',[])),
        '', 'Missing coordinates remain excluded from nearby results. Counts are per-source inputs, not distinct experiences.'])
    (d.ROOT/'output/refresh-all-latest.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true');parser.add_argument('--discover',action='store_true')
    args=parser.parse_args(argv)
    if args.offline and args.discover:parser.error('--discover requires explicit online collection')
    report={'run_id':str(uuid.uuid4()),'started_at':now().isoformat()};owned=False
    try:
        with single_run():
            owned=True
            try:
                with d.connect() as conn:
                    from backend.app import profile
                    selected_preferences=profile(conn)['preferences']
                    report.update(run_pipeline(conn,args.offline,preferences=selected_preferences,allow_prose_inference=not args.offline))
            except Exception as exc:
                report.update(status='failed',error=type(exc).__name__+': '+str(exc).splitlines()[0])
            if args.discover and report.get('status') in ('success','partial_failure'):
                report['discovery_invoked']=True
                try:
                    from location_resolution import region_codes
                    parameters=['--location-aware','--registry-only','--lat',str(selected_preferences['latitude']),
                        '--lon',str(selected_preferences['longitude']),'--radius',str(selected_preferences['radius']),
                        '--output','output/refresh-discovery.json']
                    for code in region_codes(selected_preferences):parameters+=['--region-code',code]
                    result=discovery.execute(discovery.arguments(parameters))
                    report.update(discovery_invoked=True,discovery={'network_requests':result['network_requests'],'counts':result['counts'],'registry_only':True})
                except Exception as exc:report.update(status='partial_failure',discovery_error=str(exc).splitlines()[0])
            report['completed_at']=now().isoformat();save_report(report)
    except Overlap as exc:
        report.update(status='overlap_prevented',error=str(exc),completed_at=now().isoformat());save_report(report,latest=False)
    print(d.dump({k:report[k] for k in ('run_id','status','counts','error') if k in report}))
    return {'success':0,'partial_failure':1,'failed':2,'overlap_prevented':3}[report['status']]


if __name__=='__main__':raise SystemExit(main())
