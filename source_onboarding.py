"""Explicit local URL -> permitted preview -> approval, over existing ingestion."""
from collections import Counter
from datetime import date,datetime,timezone
import json
import time
from urllib.parse import urlsplit
from uuid import uuid4
import event_db as d
import dynamic_discovery as x
import prototype as p
import refresh_all as refresh
from public_fetch import validate,PublicOpener


class PublicClient(x.Client):
    def __init__(self,budget=12,offline=False,*,prose=False,inference=True):
        super().__init__(budget,offline);self.public_opener=PublicOpener();self.formats={}
        self.deadline=time.monotonic()+90
        if prose:
            from unstructured_events import ExtractionSession
            self.prose_session=ExtractionSession(requests=inference and not offline,max_calls=2)
    def get(self,url,redirects=1):
        url=allowed_url(url)
        body,meta=super().get(url,redirects)
        text=body.decode('utf-8-sig',errors='replace').lstrip()
        if 'BEGIN:VCALENDAR' in text[:300]:kind='ics'
        elif __import__('re').search(r'<(?:\w+:)?rss\b',text[:1500],__import__('re').I):kind='rss'
        elif __import__('re').search(r'<(?:\w+:)?feed\b',text[:1500],__import__('re').I):kind='atom'
        elif text.startswith(('{','[')):kind='structured_json'
        else:kind='html_jsonld_or_scoped_calendar'
        self.formats[meta['url']]=kind
        return body,meta


def allowed_url(url):
    url=validate(url);host=x.domain(url)
    if any(host==h or host.endswith('.'+h) for h in (
        'ticketmaster.com','ticketmaster.net','livenation.com','facebook.com','instagram.com',
        'linkedin.com','twitter.com','x.com','accounts.google.com')):
        raise ValueError('Protected ticketing, social, or login source is outside local onboarding')
    return url


def prior_hold(conn,url,mode):
    host=x.domain(url)
    source=conn.execute('SELECT * FROM sources WHERE base_url=%s',('https://'+host,)).fetchone()
    if source and (not source['enabled'] or source['metadata'].get('quality_hold')):
        return 'Existing disabled/quality-held publisher requires separate permission review'
    for row in conn.execute("SELECT canonical_url,discovery_method,diagnostics FROM discovery_candidates WHERE state IN ('disabled','failed')").fetchall():
        if row.get('discovery_method')=='local_admin_preview' and row.get('diagnostics',{}).get('local_approval_required'):
            continue  # Disabled for automatic discovery, not a blanket prohibition on explicit local review.
        old_url=row['canonical_url']
        if x.domain(old_url)!=host:continue
        # A missing route is different from an access hold on the publisher.
        # Check the original cache and still enforce live robots and terms on the replacement URL.
        if (urlsplit(url).path.rstrip('/')!=urlsplit(old_url).path.rstrip('/')
                and (row.get('diagnostics') or {}).get('permission',{}).get('detail')=='Page unavailable'):
            try:
                _,old_response=x.Client(offline=True).raw(old_url)
                if old_response.get('status') in (404,410) and not old_response.get('redirect'):
                    continue
            except (RuntimeError,ValueError,OSError):
                pass
        return 'Previously blocked/failed publisher is not retried by this tool'
    if mode=='source' and source and source['metadata'].get('connector') not in ('local_public_calendar','local_single_event'):
        return 'Publisher already has an existing integration; it will not be replaced'
    return None


def collect(client,candidate,mode='source'):
    if mode=='source':
        from event_calendars import scoped_archive_rule, collect_scoped_archive, scoped_weekly_rule, collect_scoped_weekly_season
        if rule:=scoped_archive_rule(candidate['url']):
            rows,permission,issues,pages=collect_scoped_archive(client,candidate,rule)
        elif rule:=scoped_weekly_rule(candidate['url']):
            rows,permission,issues,pages=collect_scoped_weekly_season(client,candidate,rule)
        else:
            rows,permission,issues,pages=x.inspect_candidate(client,candidate)
    else:
        body,meta=client.get(candidate['url']);permission=x.permission_gate(client,body,meta)
        nodes,_,issues=x.parse_nodes(body,meta);rows=[];seen=set();pages=[meta['url']]
        for node in nodes:
            try:
                node_url=x.canonical(node.get('url'))
                if node_url and x.domain(node_url)==x.domain(meta['url']) and node_url.rstrip('/')!=meta['url'].rstrip('/'):
                    issues.append({'name':node.get('name'),'reason':'Different event permalink on this individual page; not imported'});continue
                row=x.make_record(node,meta,candidate)
                key=(row['source_event_id'],row['occurrence_key'])
                if key not in seen:rows.append(row);seen.add(key)
            except (ValueError,KeyError,TypeError) as exc:issues.append({'name':node.get('name'),'reason':str(exc)})
    if not rows and permission['status'] in refresh.ALLOWED and vars(client).get('prose_session'):
        from unstructured_events import collect as collect_prose
        for page in dict.fromkeys(pages[:3]):
            if x.domain(page)!=x.domain(candidate['url']):continue
            try:
                body,meta=client.get(page)
                if x.domain(meta['url'])!=x.domain(candidate['url']):continue
                if x.permission_gate(client,body,meta)['status'] not in refresh.ALLOWED:continue
                extracted,problems=collect_prose(client,body,meta)
                rows.extend(extracted);issues.extend(problems)
            except (ValueError,RuntimeError,OSError,x.Budget) as exc:
                issues.append({'url':page,'reason':str(exc)})
    for row in rows:
        # A non-recurring ICS/RSS event UID is stable when its schedule is corrected.
        node=row.get('source_jsonld') or {}
        if node.get('_uid'):row['occurrence_key']=node.get('_recurrence_id') or ''
        elif not node.get('@id') and x.canonical(node.get('url')):
            # The same published permalink must keep its identity in a calendar and Add Event.
            row['source_event_id']=x.canonical(node['url'])
        if candidate.get('scoped_event_cards') and node.get('_extraction')=='scoped_html_article_with_explicit_utc_calendar_dates':
            from event_calendars import card_series
            card_series(row,candidate['url'])
        if mode=='event':row['collection_method']='manual'
        from event_images import reference_evidence
        row['image_reference']=reference_evidence(row)
    return rows,permission,issues,pages


def refresh_records(client, candidate):
    rows, _, issues, _ = collect(client, candidate)
    def review_only(row):
        reasons=row.get('review_reasons',[])
        # Explicit revocations can update an exact existing identity through ingestion.
        return row.get('prose_evidence') and reasons and row['status']!='canceled' and 'tentative_or_alternate_schedule' not in reasons
    pending = [row for row in rows if review_only(row)]
    issues.extend({'name': row['name'], 'reason': row['review_reasons']} for row in pending)
    return [row for row in rows if not review_only(row)], issues


def upcoming(facts):
    now=datetime.now(timezone.utc);today=now.astimezone(p.NY).date()
    if facts['status']=='canceled':return False
    if facts['experience_type']=='ongoing':
        return not facts['end_date'] or date.fromisoformat(facts['end_date'])>=today
    end=facts['ends_at'] or facts['starts_at']
    if facts['all_day'] or facts['experience_type']=='limited_time' or not end:
        return date.fromisoformat(facts['end_date'] or facts['start_date'])>=today
    return d.timestamp(end)>now


def inspect(conn,url,mode='source',client=None,preferences=None):
    if mode not in ('source','event'):raise ValueError('Choose Add Source or Add Event')
    url=allowed_url(url)
    held=prior_hold(conn,url,mode)
    if held:raise ValueError(held)
    client=client or PublicClient(prose=True)
    if preferences is None:
        from backend.app import profile
        preferences=profile(conn)['preferences']
    candidate={'url':url,'name':x.domain(url),'category':'public_events','method':'explicit_local_url',
        'evidence':{'provided_url':url,'selection':'local_admin_preview'},'place':None}
    if mode=='source':
        existing=conn.execute('SELECT metadata FROM sources WHERE base_url=%s',('https://'+x.domain(url),)).fetchone()
        candidate['scoped_event_cards']=not existing or bool(existing['metadata'].get('scoped_event_cards'))
    start=len(client.log)
    try:
        rows,permission,issues,pages=collect(client,candidate,mode)
    except (ValueError,RuntimeError,OSError) as exc:
        rows=[];permission={'status':'restricted_or_unavailable'};issues=[{'reason':str(exc)}];pages=[]
    records=[];valid_rows=[];counts=Counter(extracted=len(rows))
    for row in rows:
        try:
            normalized=d.normalize(row,d.Evidence())
            # Preview venue inheritance may consult/register evidence; roll back any preview-side registration.
            with conn.transaction(force_rollback=True):
                from venue_resolution import enrich_record
                located,_=enrich_record(conn,normalized)
                facts=located['facts']
            if not upcoming(facts):
                counts['past_or_canceled']+=1;continue
            miles=None if facts['latitude'] is None else x.distance(preferences['latitude'],preferences['longitude'],facts['latitude'],facts['longitude'])
            review=list(facts['review_reasons'])
            if facts['latitude'] is None:review.append('unresolved_coordinates')
            valid_rows.append(row)
            records.append({'index':len(valid_rows)-1,**facts,'source_url':row['source_url'],
                'distance_miles':miles,'location_review':review,'confirmed_nearby':miles is not None and miles<=preferences['radius'] and not review})
            counts['upcoming']+=1
            if review:counts['review']+=1
            if miles is not None and miles>preferences['radius']:counts['outside_radius']+=1
            if records[-1]['confirmed_nearby']:counts['confirmed_nearby']+=1
        except (ValueError,KeyError,TypeError) as exc:
            counts['rejected']+=1;issues.append({'name':row.get('name'),'reason':str(exc)})
    ready=[row for row,record in zip(valid_rows,records) if not row.get('prose_evidence') or not record['location_review']]
    payload={'url':url,'mode':mode,'rows':valid_rows,'records':records,'permission':permission,
        'origin':{k:preferences[k] for k in ('location','latitude','longitude','radius')},
        'issues':issues,'pages':pages,'formats':{u:f for u,f in getattr(client,'formats',{}).items() if u in pages},
        'calendar_diagnostics':getattr(client,'calendar_diagnostics',[]),'counts':dict(counts),
        'eligible':bool(ready) and permission['status'] in refresh.ALLOWED,
        'prose_metrics':client.prose_session.metrics() if vars(client).get('prose_session') else None,
        'scoped_event_cards':bool(candidate.get('scoped_event_cards')),
        'requests':client.log[start:],'coverage':'All supported upcoming records on bounded fetched pages; not guaranteed complete publisher inventory.'}
    token=uuid4()
    conn.execute('INSERT INTO source_onboarding_previews(id,mode,source_url,payload) VALUES(%s,%s,%s,%s)',
        (token,mode,url,d.Jsonb(payload)))
    # Registry candidate only. Sources/events are never activated by preview.
    conn.execute('''INSERT INTO discovery_candidates(canonical_url,name,source_category,discovery_method,discovered_from,state,permission_status,diagnostics)
        VALUES(%s,%s,'public_events','local_admin_preview',%s,'disabled',%s,%s) ON CONFLICT(canonical_url) DO NOTHING''',
        (url,x.domain(url),d.Jsonb(candidate['evidence']),permission['status'],d.Jsonb({'local_approval_required':True,'preview_id':str(token),'counts':dict(counts),'issues':issues})))
    return public_preview(token,payload)


def public_preview(token,payload):
    return {'preview_id':str(token),**{k:v for k,v in payload.items() if k!='rows'},
        'approval_required':True,'expires_in_seconds':3600}


def approve(conn,token,approved=False):
    if approved is not True:raise ValueError('Explicit local approval is required')
    saved=conn.execute('SELECT * FROM source_onboarding_previews WHERE id=%s FOR UPDATE',(token,)).fetchone()
    if not saved:raise ValueError('Preview not found')
    if saved['approved_at']:return saved['result']
    if saved['expires_at']<=datetime.now(timezone.utc):raise ValueError('Preview expired; inspect the source again')
    payload=saved['payload'];mode=saved['mode'];url=allowed_url(saved['source_url'])
    if not payload['eligible'] or payload['permission']['status'] not in refresh.ALLOWED:
        raise ValueError('Unsupported, restricted, or undated source cannot be approved')
    held=prior_hold(conn,url,mode)
    if held:raise ValueError(held)
    held_indices={r['index'] for r in payload['records'] if r['location_review']}
    rows=[row for i,row in enumerate(payload['rows']) if not row.get('prose_evidence') or i not in held_indices]
    bases={d.normalize(row,d.Evidence())['base_url'] for row in rows}
    if len(bases)!=1:raise ValueError('Multiple publisher namespaces require separate source review')
    base=next(iter(bases));host=x.domain(base)
    with refresh.single_run(),conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(87213102)')
        source=conn.execute('SELECT * FROM sources WHERE base_url=%s',(base,)).fetchone()
        if source is None:
            source=conn.execute('INSERT INTO sources(publisher,base_url,enabled) VALUES(%s,%s,false) RETURNING *',(host,base)).fetchone()
        run=d.new_run(conn,'local_approval:'+url,{'preview_id':str(token),'mode':mode})
        counts,errors=refresh.ingest(conn,rows,run,source,refresh.protected_urls(conn),best_effort_images=True)
        if not (counts['new']+counts['updated']+counts['unchanged']):
            raise ValueError('No current supported records could be imported; source not activated')
        d.finish_run(conn,run,counts,errors)
        connector='local_public_calendar' if mode=='source' else 'local_single_event'
        metadata={'connector':connector,'calendar_url':url,'permission':payload['permission'],'approved_preview':str(token)}
        if payload.get('scoped_event_cards'):
            metadata['scoped_event_cards']=True
        if any(row.get('prose_evidence') for row in rows):
            metadata['unstructured_extraction']=True
        if mode=='source' or not source['enabled']:
            conn.execute('''UPDATE sources SET enabled=true,source_category='locally_approved_public_events',
                collection_method=%s,access_limitations=%s,metadata=metadata||%s::jsonb WHERE id=%s''',
                ('automated_connector' if mode=='source' else 'manual',payload['permission']['status'],d.Jsonb(metadata),source['id']))
        if mode=='source':
            conn.execute('''UPDATE discovery_candidates SET source_id=%s,state='active',permission_status=%s,
                last_successful_at=now(),last_event_at=now(),diagnostics=diagnostics||%s::jsonb WHERE canonical_url=%s''',
                (source['id'],payload['permission']['status'],d.Jsonb({'local_approval_required':False,'approved_preview':str(token),'counts':dict(counts)}),url))
        result={'approved':True,'mode':mode,'source_url':url,'source_base_url':base,
            'source_activated':mode=='source','run_id':str(run),'counts':dict(counts),'issues':errors}
        conn.execute('UPDATE source_onboarding_previews SET approved_at=now(),result=%s WHERE id=%s',(d.Jsonb(result),token))
        return result


if __name__=='__main__':
    import argparse
    from uuid import UUID
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    preview=commands.add_parser('preview')
    preview.add_argument('url')
    preview.add_argument('--mode',choices=('source','event'),default='source')
    preview.add_argument('--offline',action='store_true',help='Only use saved publisher and model evidence')
    approval=commands.add_parser('approve')
    approval.add_argument('preview_id',type=UUID)
    args=parser.parse_args()
    with d.connect() as conn:
        if args.command=='preview':
            result=inspect(conn,args.url,args.mode,PublicClient(budget=12,offline=args.offline,prose=True))
        else:
            result=approve(conn,args.preview_id,approved=True)
    print(d.dump(result).encode('ascii','backslashreplace').decode())
