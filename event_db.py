"""PostgreSQL import, incremental upsert and bounded event retrieval. No network ingestion."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import date, datetime, timezone, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
import uuid

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'.vendor'))
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from zoneinfo import ZoneInfo

INPUTS=['output/events.json','output/nj-discovery.json','output/broad-discovery.json']
FACTS=['title','description','category','experience_type','start_date','end_date','starts_at','ends_at',
       'all_day','time_zone','venue','address','city','state','latitude','longitude','coordinates_evidence',
       'status','requires_review','review_reasons']


def dump(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,default=str,separators=(',',':'))
def digest(value):return hashlib.sha256(dump(value).encode()).hexdigest()
def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value,indent=2,ensure_ascii=False,default=str),encoding='utf-8')


def config():
    envfile=ROOT/'.env.local'
    values={}
    if envfile.exists():
        values=dict(line.split('=',1) for line in envfile.read_text(encoding='utf-8').splitlines() if line and not line.startswith('#'))
    return {**values,**os.environ}


def connect():
    cfg=config()
    # Error messages omit DSNs/passwords.
    try:
        if cfg.get('DATABASE_URL'):
            return psycopg.connect(cfg['DATABASE_URL'],connect_timeout=5,row_factory=dict_row)
        return psycopg.connect(host=cfg.get('PGHOST','127.0.0.1'),port=cfg.get('PGPORT','55432'),
            dbname=cfg.get('PGDATABASE','things_to_do'),user=cfg.get('PGUSER','things_to_do'),
            password=cfg.get('PGPASSWORD'),connect_timeout=5,row_factory=dict_row)
    except psycopg.OperationalError:
        raise RuntimeError('PostgreSQL connection failed; check .env.local/environment and db_bootstrap.py status') from None


def migrate(conn):
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(87213101)')
        conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())')
        for path in sorted((ROOT/'migrations').glob('*.sql')):
            sql=path.read_text(encoding='utf-8');sha=hashlib.sha256(sql.encode()).hexdigest()
            previous=conn.execute('SELECT sha256 FROM schema_migrations WHERE version=%s',(path.name,)).fetchone()
            if previous:
                if previous['sha256']!=sha:raise ValueError('Applied migration checksum changed: '+path.name)
                continue
            conn.execute(sql)
            conn.execute('INSERT INTO schema_migrations(version,sha256) VALUES (%s,%s)',(path.name,sha))


def timestamp(value):
    if value is None:return None
    dt=datetime.fromisoformat(str(value))
    if dt.tzinfo is None:raise ValueError('Timestamp has no UTC offset')
    return dt.astimezone(timezone.utc)


class Evidence:
    def __init__(self):self.hashes={};self.raw={}
    def verify(self,provenance):
        for item in provenance:
            if not item.get('snapshot'):continue
            path=(ROOT/str(item['snapshot']).replace('\\','/')).resolve()
            if not path.is_relative_to(ROOT):raise ValueError('Evidence path escapes workspace')
            if path not in self.hashes:self.hashes[path]=hashlib.sha256(path.read_bytes()).hexdigest()
            if not item.get('snapshot_sha256') or self.hashes[path]!=item['snapshot_sha256']:
                raise ValueError('Evidence snapshot hash mismatch')
    def coordinates(self,row):
        # Only source-provided coordinates with exact GUID/title/start matches; no geocoding.
        if row.get('source')!='nyc_parks':return None,None,None
        for ev in row.get('provenance',[]):
            if not ev.get('snapshot'):continue
            path=ROOT/ev['snapshot'].replace('\\','/')
            if path not in self.raw:self.raw[path]={r.get('guid'):r for r in json.loads(path.read_text(encoding='utf-8'))}
            original=self.raw[path].get(str(row['source_event_id']))
            if not original:continue
            if original.get('title')!=row['name']:continue
            source_dt=datetime.fromisoformat(original['starttime']).replace(tzinfo=ZoneInfo(row['timezone']))
            if source_dt.astimezone(timezone.utc)!=timestamp(row['starts_at']):continue
            try:
                lat,lon=map(float,original['coordinates'].split(','))
                if not (-90<=lat<=90 and -180<=lon<=180):continue
                return lat,lon,{'verification':'publisher_feed_not_independent_geocode','field':'coordinates',
                    'source_event_id':row['source_event_id'],'snapshot':ev['snapshot'],'sha256':ev['snapshot_sha256']}
            except (ValueError,TypeError,KeyError):continue
        return None,None,None


def normalize(row,evidence=None):
    title=row.get('name') or row.get('title');url=row.get('source_url')
    if not title or not title.strip():raise ValueError('Missing title')
    if not url or urlsplit(url).scheme not in ('http','https') or not urlsplit(url).netloc:raise ValueError('Invalid source URL')
    zone=row.get('timezone','America/New_York');ZoneInfo(zone)
    starts=timestamp(row.get('starts_at'));ends=timestamp(row.get('ends_at'))
    start_date=row.get('date') or row.get('start_date');end_date=row.get('end_date')
    if start_date:date.fromisoformat(start_date)
    if end_date:date.fromisoformat(end_date)
    kind=row.get('experience_type','scheduled')
    if kind not in ('scheduled','limited_time','ongoing'):raise ValueError('Unknown experience type')
    if kind=='scheduled' and not start_date:raise ValueError('Scheduled record needs date')
    if kind=='limited_time' and (not start_date or not end_date):raise ValueError('Limited-time needs explicit date range')
    if ends and starts and ends<starts:raise ValueError('End precedes start')
    if start_date and end_date and end_date<start_date:raise ValueError('End date precedes start date')
    if starts and start_date and starts.astimezone(ZoneInfo(zone)).date().isoformat()!=start_date:raise ValueError('Date conflicts with zoned start')
    if ends and end_date and ends.astimezone(ZoneInfo(zone)).date().isoformat()!=end_date:raise ValueError('End date conflicts with zoned end')
    flags=row.get('quality_flags',[])
    if any(re.search('conflict|invalid|end_not_after',f,re.I) for f in flags):raise ValueError('Conflicting quality flag')
    provenance=row.get('provenance') or []
    if evidence:evidence.verify(provenance)
    discovered=timestamp(row.get('discovered_at'))
    if not discovered:raise ValueError('Missing discovery timestamp')
    observed=max([timestamp(p['retrieved_at']) for p in provenance if p.get('retrieved_at')] or [discovered])
    method='automated_connector' if row.get('source') in ('nyc_parks','princeton_public_ical') else row.get('collection_method','research_assisted')
    if method not in ('automated_connector','research_assisted','manual'):raise ValueError('Invalid collection method')
    lat=lon=coord_evidence=None
    if evidence:lat,lon,coord_evidence=evidence.coordinates(row)
    # Reusable imports can accept explicit verified coordinates, never an inferred city centroid.
    if row.get('latitude') is not None or row.get('longitude') is not None:
        lat,lon=row.get('latitude'),row.get('longitude');coord_evidence=row.get('coordinates_evidence')
        if lat is None or lon is None or not coord_evidence:raise ValueError('Coordinate pair needs evidence')
        lat,lon=float(lat),float(lon)
        if not (-90<=lat<=90 and -180<=lon<=180):raise ValueError('Coordinates out of range')
    status=row.get('status','listed').lower()
    if status in ('cancelled','canceled') or re.search(r'\bcancell?ed\b',title,re.I):status='canceled'
    if status not in ('listed','scheduled','tentative','sold_out','canceled'):raise ValueError('Invalid status')
    reviews=list(row.get('review_reasons') or [])
    if kind=='scheduled' and starts and ends and ends-starts>timedelta(days=1):reviews.append('multi_day_scheduled_range_needs_review')
    if kind=='scheduled' and not starts and not row.get('all_day'):reviews.append('time_unknown_not_all_day')
    category=row.get('category')
    # Dynamic extraction already supplies the app's category mapper result as
    # its single source category. prototype.make_event's broad taxonomy must
    # not reduce workshop/concert/seasonal to learning/arts/other a second time.
    categories=row.get('source_categories')
    if row.get('source')=='dynamic_discovery' and isinstance(categories,list) and len(categories)==1 and isinstance(categories[0],str):category=categories[0]
    facts=dict(title=title.strip(),description=row.get('description'),category=category,experience_type=kind,
        start_date=start_date,end_date=end_date,starts_at=starts.isoformat() if starts else None,ends_at=ends.isoformat() if ends else None,
        all_day=bool(row.get('all_day')),time_zone=zone,venue=row.get('venue'),address=row.get('location') or row.get('address'),
        city=row.get('city'),state=row.get('state'),latitude=lat,longitude=lon,coordinates_evidence=coord_evidence,
        status=status,requires_review=bool(reviews),review_reasons=reviews)
    # Publisher namespace + external ID stays stable when a single occurrence is rescheduled.
    external=str(row.get('source_event_id') or row.get('id') or url)
    occurrence=str(row.get('occurrence_key') or '')
    publisher=urlsplit(url).netloc.lower().removeprefix('www.')
    match=None
    if starts and facts['venue'] and facts['address']:
        normalize_text=lambda value:re.sub(r'\W+',' ',value.casefold()).strip()
        match=digest([normalize_text(title),starts.isoformat(),normalize_text(facts['venue']),normalize_text(facts['address'])])
    return {'facts':facts,'facts_hash':digest(facts),'match_key':match,'publisher':publisher,'base_url':'https://'+publisher,
        'external_id':external,'occurrence_key':occurrence,'original_url':url,'method':method,'discovered_at':discovered,
        'observed_at':observed,'payload_hash':digest(row),'raw':row,'evidence':provenance}


def new_run(conn,label,metadata=None):
    run_id=uuid.uuid4()
    conn.execute("INSERT INTO ingestion_runs(id,input_label,status,metadata) VALUES (%s,%s,'running',%s)",(run_id,label,Jsonb(metadata or {})))
    return run_id


def observation_wins(observed_at,last_verified_at,rank_key,authority):
    if last_verified_at is None or observed_at>last_verified_at:return True
    if observed_at<last_verified_at:return False
    return authority is None or authority['observed_at']<observed_at or rank_key>=authority['rank_key']


def upsert(conn,record,run_id,*,update_images=True):
    """Caller owns transaction; exact matches only, observations append on new payloads."""
    from venue_resolution import enrich_record,save_resolution
    source=conn.execute('SELECT id FROM sources WHERE base_url=%s',(record['base_url'],)).fetchone()
    if not source:
        source=conn.execute('INSERT INTO sources(publisher,base_url) VALUES (%s,%s) RETURNING id',(record['publisher'],record['base_url'])).fetchone()
    record,resolution=enrich_record(conn,record)
    sid=source['id'];key=(sid,record['external_id'],record['occurrence_key'])
    link=conn.execute('SELECT * FROM event_sources WHERE source_id=%s AND external_id=%s AND occurrence_key=%s FOR UPDATE',key).fetchone()
    event=conn.execute('SELECT * FROM events WHERE id=%s FOR UPDATE',(link['event_id'],)).fetchone() if link else None
    duplicate=False
    if event is None and record['match_key']:
        event=conn.execute('SELECT * FROM events WHERE match_key=%s FOR UPDATE',(record['match_key'],)).fetchone()
        duplicate=event is not None
    facts=record['facts'];outcome='unchanged'
    rank_key=dump([record['base_url'],record['external_id'],record['occurrence_key'],record['payload_hash']])
    authority=conn.execute('SELECT * FROM event_fact_authority WHERE event_id=%s',(event['id'],)).fetchone() if event else None
    fresh=event is None or observation_wins(record['observed_at'],event['last_verified_at'],rank_key,authority)
    # Identical source payloads still need authority election after a migration/configuration change.
    if link and link['latest_payload_hash']==record['payload_hash'] and not fresh:
        save_resolution(conn,link['event_id'],resolution)
        return 'unchanged',str(link['event_id']),False
    # Retain a reviewed location overlay across source refreshes at the SAME address.
    # A changed address clears the overlay; location checks do not refresh event availability.
    if event and facts['latitude'] is None and event['coordinates_evidence'] and (event['address']==facts['address'] or
            (event['coordinates_evidence'].get('event_payload_hash')==record['payload_hash'] and facts['address'] is None)):
        if event['coordinates_evidence'].get('location_overlay'):
            facts={**facts,**{k:event[k] for k in ('venue','address','city','state','latitude','longitude','coordinates_evidence')}}
            record={**record,'facts':facts,'facts_hash':digest(facts)}
    values=[Jsonb(facts[k]) if k in ('coordinates_evidence','review_reasons') and facts[k] is not None else facts[k] for k in FACTS]
    if event is None:
        eid=uuid.uuid4()
        fields=['id','match_key',*FACTS,'first_discovered_at','last_verified_at','facts_hash']
        conn.execute('INSERT INTO events('+','.join(fields)+') VALUES ('+','.join(['%s']*len(fields))+')',
                     [eid,record['match_key'],*values,record['discovered_at'],record['observed_at'],record['facts_hash']])
        outcome='new'
    else:
        eid=event['id']
        if fresh and event['facts_hash']!=record['facts_hash']:
            conn.execute('UPDATE events SET '+','.join(k+'=%s' for k in FACTS)+',match_key=%s,facts_hash=%s,last_updated_at=clock_timestamp(),last_verified_at=%s WHERE id=%s',
                         [*values,record['match_key'],record['facts_hash'],record['observed_at'],eid]);outcome='updated'
        elif fresh and record['observed_at']>event['last_verified_at']:
            conn.execute('UPDATE events SET last_verified_at=%s WHERE id=%s',(record['observed_at'],eid))
        if record['discovered_at']<event['first_discovered_at']:
            conn.execute('UPDATE events SET first_discovered_at=%s WHERE id=%s',(record['discovered_at'],eid))
    if link is None:
        link=conn.execute('''INSERT INTO event_sources(event_id,source_id,external_id,occurrence_key,original_url,
            collection_method,independently_refreshable,discovered_at,last_checked_at,latest_observed_at,latest_payload_hash)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            [eid,*key,record['original_url'],record['method'],record['method']=='automated_connector',record['discovered_at'],
             record['observed_at'],record['observed_at'],record['payload_hash']]).fetchone()
    elif record['observed_at']>=link['latest_observed_at']:
        conn.execute('UPDATE event_sources SET original_url=%s,last_checked_at=%s,latest_observed_at=%s,latest_payload_hash=%s WHERE id=%s',
                     (record['original_url'],record['observed_at'],record['observed_at'],record['payload_hash'],link['id']))
    conn.execute('''INSERT INTO source_observations(event_source_id,run_id,observed_at,payload_hash,record,evidence)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(event_source_id,payload_hash) DO NOTHING''',
        (link['id'],run_id,record['observed_at'],record['payload_hash'],Jsonb(record['raw']),Jsonb(record['evidence'])))
    save_resolution(conn,eid,resolution)
    if fresh:
        conn.execute('''INSERT INTO event_fact_authority(event_id,observed_at,rank_key) VALUES (%s,%s,%s)
            ON CONFLICT(event_id) DO UPDATE SET observed_at=excluded.observed_at,rank_key=excluded.rank_key
            WHERE (event_fact_authority.observed_at,event_fact_authority.rank_key)
            IS DISTINCT FROM (excluded.observed_at,excluded.rank_key)''',(eid,record['observed_at'],rank_key))
        if update_images:
            from event_images import store as store_image
            store_image(conn,eid,record['raw'])
    return outcome,str(eid),duplicate


def finish_run(conn,run_id,counts,errors):
    conn.execute('''UPDATE ingestion_runs SET finished_at=clock_timestamp(),status='success',records_processed=%s,
        new_events=%s,updated_events=%s,unchanged_events=%s,duplicate_records=%s,rejected_records=%s,errors=%s WHERE id=%s''',
        (counts['processed'],counts['new'],counts['updated'],counts['unchanged'],counts['duplicates'],counts['rejected'],Jsonb(errors),run_id))


def import_files(conn,files):
    reports=[];evidence=Evidence()
    for label in files:
        path=ROOT/label;raw=path.read_bytes();data=json.loads(raw);rows=data['events'];counts=Counter();errors=[];excluded=Counter();seen={}
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(87213102)')
            run_id=new_run(conn,label,{'input_sha256':hashlib.sha256(raw).hexdigest(),'policy':'accepted_snapshot_records_only'})
            for i,row in enumerate(rows):
                counts['processed']+=1
                reason=row.get('display_exclusion_reason')
                if reason:
                    counts['rejected']+=1;excluded[reason]+=1;continue
                try:
                    with conn.transaction():
                        record=normalize(row,evidence)
                        identity=(record['publisher'],record['external_id'],record['occurrence_key'])
                        if identity in seen:
                            if seen[identity]==record['payload_hash']:
                                counts['duplicates']+=1;continue
                            raise ValueError('Ambiguous reused source ID: provide explicit occurrence_key')
                        seen[identity]=record['payload_hash']
                        outcome,eid,duplicate=upsert(conn,record,run_id)
                        counts[outcome]+=1
                        if duplicate:counts['duplicates']+=1
                except (ValueError,OSError,psycopg.Error) as exc:
                    counts['rejected']+=1;excluded['validation_error']+=1
                    errors.append({'row':i,'input_id':row.get('id'),'error':type(exc).__name__+': '+str(exc).splitlines()[0]})
            finish_run(conn,run_id,counts,errors)
        reports.append({'run_id':str(run_id),'input':label,'input_sha256':hashlib.sha256(raw).hexdigest(),
                        'counts':dict(counts),'exclusions':dict(excluded),'errors':errors})
    return reports


def upcoming(conn,*,as_of=None,from_date=None,to_date=None,category=None,lat=40.76729,lon=-74.597766,
             radius=20,all_locations=False,city=None,limit=25,offset=0,fresh_days=30):
    as_of=as_of or datetime.now(timezone.utc)
    from_date=from_date or as_of.astimezone(ZoneInfo('America/New_York')).date()
    to_date=to_date or from_date+timedelta(days=365)
    if from_date>to_date:raise ValueError('Date range is reversed')
    if not -90<=lat<=90 or not -180<=lon<=180 or not math.isfinite(radius) or radius<0:raise ValueError('Invalid geographic filter')
    if not 1<=limit<=100 or offset<0 or fresh_days<1:raise ValueError('Invalid pagination/freshness')
    conditions=['eligible_event(e,%s,%s)',
        'EXISTS (SELECT 1 FROM event_sources es JOIN sources s ON s.id=es.source_id WHERE es.event_id=e.id AND s.enabled)',
        '(e.start_date IS NULL OR e.start_date<=%s)',
        '''(CASE WHEN e.all_day THEN coalesce(e.end_date,e.start_date+1)>%s
            ELSE coalesce(e.end_date,e.start_date,%s)>=%s END)''']
    args=[as_of,fresh_days,to_date,from_date,from_date,from_date]
    if category:conditions.append('e.category=%s');args.append(category)
    if city:conditions.append('lower(e.city)=lower(%s)');args.append(city)
    if not all_locations:
        conditions+=['e.latitude IS NOT NULL','distance_miles(%s,%s,e.latitude,e.longitude)<=%s'];args += [lat,lon,radius]
    sql='''SELECT e.*,distance_miles(%s,%s,e.latitude,e.longitude) AS distance_miles,
        (SELECT jsonb_agg(jsonb_build_object('url',s.original_url,'collection_method',s.collection_method,
           'independently_refreshable',s.independently_refreshable)) FROM event_sources s WHERE s.event_id=e.id) AS sources
        FROM events e WHERE '''+' AND '.join(conditions)+''' ORDER BY coalesce(e.starts_at,
        (e.start_date::timestamp AT TIME ZONE e.time_zone)),e.id LIMIT %s OFFSET %s'''
    return conn.execute(sql,[lat,lon,*args,limit,offset]).fetchall()


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('migrate');sub.add_parser('stats')
    imp=sub.add_parser('import');imp.add_argument('--files',nargs='+',default=INPUTS)
    imp.add_argument('--report',default='output/db-import.json')
    detail=sub.add_parser('details');detail.add_argument('id',type=uuid.UUID)
    listing=sub.add_parser('upcoming');listing.add_argument('--from',dest='from_date',type=date.fromisoformat)
    listing.add_argument('--to',dest='to_date',type=date.fromisoformat);listing.add_argument('--category');listing.add_argument('--city')
    cfg=config()
    listing.add_argument('--origin-lat',type=float,default=float(cfg.get('EVENT_ORIGIN_LAT',40.76729)))
    listing.add_argument('--origin-lon',type=float,default=float(cfg.get('EVENT_ORIGIN_LON',-74.597766)))
    listing.add_argument('--radius',type=float,default=float(cfg.get('EVENT_RADIUS_MILES',20)))
    listing.add_argument('--all-locations',action='store_true',help='Explicitly disable radius filtering; unknown coordinates remain unknown')
    listing.add_argument('--limit',type=int,default=25);listing.add_argument('--offset',type=int,default=0)
    args=parser.parse_args()
    with connect() as conn:
        if args.command=='migrate':migrate(conn);result={'migrations':'applied_or_already_current'}
        elif args.command=='import':
            result=import_files(conn,args.files);write(ROOT/args.report,result)
        elif args.command=='upcoming':
            result=upcoming(conn,from_date=args.from_date,to_date=args.to_date,category=args.category,city=args.city,
                lat=args.origin_lat,lon=args.origin_lon,radius=args.radius,all_locations=args.all_locations,limit=args.limit,offset=args.offset)
        elif args.command=='details':
            result=conn.execute('SELECT * FROM events WHERE id=%s',(args.id,)).fetchone()
            if result:
                result['sources']=conn.execute('SELECT * FROM event_sources WHERE event_id=%s',(args.id,)).fetchall()
                result['observations']=conn.execute('''SELECT o.* FROM source_observations o JOIN event_sources s
                    ON s.id=o.event_source_id WHERE s.event_id=%s ORDER BY o.observed_at''',(args.id,)).fetchall()
        else:
            result={'events':conn.execute('SELECT count(*) AS total,count(*) FILTER (WHERE latitude IS NOT NULL) AS with_coordinates,count(*) FILTER (WHERE requires_review) AS needs_review FROM events').fetchone(),
                'methods':conn.execute('SELECT collection_method,count(*) FROM event_sources GROUP BY 1').fetchall()}
    print(json.dumps(result,indent=2,ensure_ascii=True,default=str))


if __name__=='__main__':main()
