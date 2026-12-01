"""Fixed-command worker for one persisted, bounded app request; not a daemon."""
import argparse
from datetime import datetime,timezone
from uuid import UUID
import event_db as d
import refresh_all
from backend import replenishment as r


def execute(job_id):
    from backend.app import catalog
    with refresh_all.single_run(),d.connect() as conn:
        job=conn.execute('SELECT * FROM feed_discovery_jobs WHERE id=%s',(job_id,)).fetchone()
        if not job or job['status']!='queued' or job['deadline_at']<=r.now():raise RuntimeError('Job is unavailable or expired')
        context=job['context']
        conn.execute("UPDATE feed_discovery_jobs SET status='running',progress='Refreshing permitted active sources' WHERE id=%s",(job_id,));conn.commit()
        def progress(message):
            conn.execute('UPDATE feed_discovery_jobs SET progress=%s WHERE id=%s',(message,job_id));conn.commit()
        report=refresh_all.run_pipeline(conn,offline=context['mode']=='offline',limits=context['limits'],priority_sources=context['priority_sources'],progress=progress,
            preferences=context['preferences'],radius=context['scope']['radius'])
        expansion=None
        remaining=context['limits']['max_http_requests']-report['network_requests']
        if job['trigger']=='manual' and remaining>0 and context['scope']['radius']>0 and (job['deadline_at']-r.now()).total_seconds()>=30:
            import dynamic_discovery as discovery
            pref=context['preferences'];arguments=['--location-aware','--lat',str(pref['latitude']),'--lon',str(pref['longitude']),
                '--radius',str(context['scope']['radius']),'--max-candidates',str(min(8,context['limits']['dynamic_max_candidates'])),
                '--max-requests',str(remaining),'--max-seconds',str(max(30,int((job['deadline_at']-r.now()).total_seconds()))),
                '--output',str(d.ROOT/'output/feed-discovery'/(str(job_id)+'-sources.json'))]
            from location_resolution import region_codes
            for code in region_codes(pref):arguments+=['--region-code',code]
            if context['mode']=='offline':
                # Offline app checks must not discover/fetch a new geographic query.
                expansion={'network_requests':0,'counts':{},'diagnostics':{'offline':'New acquisition deferred; existing refresh remains cached'}}
            else:
                progress('Investigating source coverage for the selected coordinates')
                expansion=discovery.execute(discovery.arguments(arguments))
        after=r.feed(conn,r.Scope(**context['scope']),preferences=context['preferences'])
        keys={i['key'] for i in after['items']};new_keys=keys-set(context['before_eligible_keys'])
        new_catalog=set(catalog(conn))-set(context['before_catalog_keys'])
        new_rows=conn.execute('SELECT id,requires_review,latitude FROM events WHERE NOT(id=ANY(%s::uuid[]))',(context['before_event_ids'],)).fetchall()
        result={'sources_refreshed':report['sources'],'geographic_routing':report['geographic_routing'],
            'new_source_candidates':len(expansion.get('plan',[])) if expansion else 0,'source_expansion_invoked':bool(expansion),
            'source_expansion':expansion,'network_requests':report['network_requests']+(expansion.get('network_requests',0) if expansion else 0),'new_occurrences':len(new_rows),'new_catalog_experiences':len(new_catalog),
            'new_candidates_awaiting_review':sum(row['requires_review'] or row['latitude'] is None for row in new_rows),
            'newly_verified_catalog_experiences':len(new_catalog&keys),'newly_eligible_count':len(new_keys),
            'newly_eligible_keys':sorted(new_keys),'refresh_status':report['status'],'counts':report['counts'],
            'mode':context['mode'],'limits':context['limits'],'scope':context['scope'],
            'message':('Newly eligible experiences are available.' if new_keys else 'No newly eligible experiences found for this search.'),
            'limitations':'Uses observed source geography and bounded geographic/organizer discovery; missing regional data or denied public APIs limit coverage. No unrestricted web search.'}
        state='completed' if any(s['status'] in ('success','no_records') for s in report['sources']) or not report['sources'] else 'failed'
        conn.execute('UPDATE feed_discovery_jobs SET status=%s,progress=%s,result=%s,error=%s,finished_at=now() WHERE id=%s',
            (state,result['message'],d.Jsonb(result),'All selected source attempts failed' if state=='failed' else None,job_id));conn.commit()
        d.write(d.ROOT/'output/feed-discovery'/(str(job_id)+'.json'),{'job_id':job_id,'completed_at':datetime.now(timezone.utc),'result':result})
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--job-id',type=UUID,required=True);args=parser.parse_args()
    try:print(d.dump(execute(args.job_id)))
    except Exception as exc:
        r.finish_failed(args.job_id,type(exc).__name__+': '+str(exc).splitlines()[0]);raise
