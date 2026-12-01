"""Bounded read-only Ticketmaster assessment; never an ingestion connector.

Responses exist in memory only. No authenticated URL, response body, image URL,
API key or Consumer Secret is written to a log/report. PostgreSQL is read-only.
"""
import argparse
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
import time
import unicodedata
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode,urlsplit,urlunsplit,quote
from urllib.request import Request,build_opener
from zoneinfo import ZoneInfo
import event_db as d
from dynamic_discovery import distance
from nj_discovery import NoRedirect

ENDPOINT='https://app.ticketmaster.com/discovery/v2/events.json'
DOC='https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/'
TERMS='https://developer.ticketmaster.com/support/terms-of-use/'
FAQ='https://developer.ticketmaster.com/support/faq/'
STARTED='https://developer.ticketmaster.com/products-and-docs/apis/getting-started/'


def geohash(lat,lon,precision=9):
    alphabet='0123456789bcdefghjkmnpqrstuvwxyz';ranges=[[-180.,180.],[-90.,90.]]
    values=[lon,lat];result='';value=bits=0
    for i in range(precision*5):
        axis=i%2;lo,hi=ranges[axis];mid=(lo+hi)/2;bit=int(values[axis]>=mid)
        ranges[axis]=[mid,hi] if bit else [lo,mid]
        value=value*2+bit;bits+=1
        if bits==5:result+=alphabet[value];value=bits=0
    return result


def normalized(value):
    text=unicodedata.normalize('NFKD',str(value or '').casefold()).replace('&',' and ')
    return re.sub(r'[^a-z0-9]+',' ',text).strip()


def public_link(value):
    """Only a credential-free publisher permalink, never API/self/image links."""
    try:
        parts=urlsplit(value or '')
        if parts.scheme not in ('http','https') or parts.username or parts.password:return None
        host=(parts.hostname or '').lower()
        if not any(host==s or host.endswith('.'+s) for s in ('ticketmaster.com','ticketweb.com','universe.com','frontgatetickets.com','livenation.com')):return None
        if host=='app.ticketmaster.com':return None
        return urlunsplit((parts.scheme,parts.netloc,parts.path,'',''))
    except ValueError:return None


def clean_output(value,secrets):
    """Last-line defense against credentials accidentally echoed by a provider."""
    if isinstance(value,dict):return {k:clean_output(v,secrets) for k,v in value.items()}
    if isinstance(value,list):return [clean_output(v,secrets) for v in value]
    if isinstance(value,str):
        for secret in secrets:
            if secret:
                value=value.replace(secret,'[redacted]').replace(quote(secret,safe=''),'[redacted]')
        # Reports have no reason to contain authentication query parameters.
        value=re.sub(r'(?i)(?:apikey|api_key|consumer_secret)=[^\s&\"<>]+','credential=[redacted]',value)
    return value


class AssessmentClient:
    def __init__(self,key,agent='ThingsToDoNearMe/phase3n (read-only API feasibility)'):
        self._key=key;self._agent=agent;self.requests=[];self.last=0.;self.opener=build_opener(NoRedirect)
    def page(self,params):
        if len(self.requests)>=5:raise RuntimeError('Five-request assessment limit reached')
        time.sleep(max(0,1-(time.monotonic()-self.last)));self.last=time.monotonic()
        log={'page':params['page'],'status':None};self.requests.append(log)
        # The query credential is required by the official Discovery documentation.
        # This URL is local to this function and must never be logged or returned.
        request=Request(ENDPOINT+'?'+urlencode({**params,'apikey':self._key}),
            headers={'Accept':'application/json','User-Agent':self._agent})
        try:
            with self.opener.open(request,timeout=20) as response:
                log['status']=response.status
                log['quota']={}
                for name in ('Rate-Limit','Rate-Limit-Available','Rate-Limit-Over','Rate-Limit-Reset'):
                    try:log['quota'][name]=int(response.headers[name])
                    except (TypeError,ValueError,KeyError):pass
                body=response.read(8_000_001)
                if len(body)>8_000_000:log['error']='response_size_limit';return None
                data=json.loads(body)
                if 'fault' in data:log['error']='provider_fault_body_not_logged';return None
                if not isinstance(data.get('page'),dict):log['error']='unexpected_response_shape';return None
                return data
        except HTTPError as exc:
            log.update(status=exc.code,error={401:'authentication_rejected',403:'access_denied',429:'quota_or_rate_limit'}.get(exc.code,'http_failure'))
            # Keep only sanitized provider diagnostics, never raw fault bodies or links.
            try:
                fault=json.loads(exc.read(64000));details=[]
                for item in fault.get('errors',[]):
                    if isinstance(item,dict):details.append({k:item[k] for k in ('code','detail') if isinstance(item.get(k),str)})
                safe=clean_output(details,[self._key])
                log['provider_errors']=[{k:re.sub(r'https?://\S+','[URL omitted]',v)[:500] for k,v in e.items()} for e in safe]
            except (ValueError,TypeError,OSError):pass
        except (OSError,URLError):log['error']='connection_or_timeout_failure'
        except (ValueError,TypeError):log['error']='invalid_json_response'
        return None


def interpreted(event,lat,lon,now,end,radius=20):
    reasons=[];dates=event.get('dates') or {};start=dates.get('start') or {};status=(dates.get('status') or {}).get('code')
    clock=None;local_date=start.get('localDate')
    try:
        if start.get('dateTime'):clock=d.timestamp(start['dateTime'])
        elif start.get('localTime') and local_date and dates.get('timezone'):
            clock=datetime.fromisoformat(local_date+'T'+start['localTime']).replace(tzinfo=ZoneInfo(dates['timezone'])).astimezone(timezone.utc)
    except (ValueError,KeyError):reasons.append('invalid_schedule')
    if not clock:reasons.append('exact_start_unavailable')
    elif clock<now or clock>end:reasons.append('outside_upcoming_window')
    if start.get('dateTBA') or start.get('dateTBD') or start.get('timeTBA') or start.get('noSpecificTime'):reasons.append('unconfirmed_schedule')
    if status in ('canceled','cancelled'):reasons.append('canceled')
    elif status in ('postponed','rescheduled'):reasons.append('schedule_change_needs_review')
    venues=(event.get('_embedded') or {}).get('venues') or []
    venue=venues[0] if len(venues)==1 else {};point=venue.get('location') or {};a=b=miles=None
    try:
        a=float(point['latitude']);b=float(point['longitude'])
        if not math.isfinite(a+b) or not -90<=a<=90 or not -180<=b<=180:raise ValueError()
        miles=distance(lat,lon,a,b)
    except (ValueError,TypeError,KeyError):a=b=None;reasons.append('coordinates_missing_or_invalid')
    if len(venues)!=1:reasons.append('ambiguous_or_missing_venue')
    if miles is not None and miles>radius:reasons.append('outside_'+format(radius,'g')+'_miles')
    classifications=event.get('classifications') or []
    facets=sorted({c[k]['name'] for c in classifications for k in ('segment','genre','subGenre') if isinstance(c.get(k),dict) and c[k].get('name') not in (None,'Undefined')})
    kinds=[str(c.get(k,{}).get('name','')).casefold() for c in classifications for k in ('type','subType') if isinstance(c.get(k),dict)]
    if any(k in ('parking','merchandise','donation') for k in kinds) or re.search(r'\bparking (?:passes?|permits?)\b|\bticket upgrade\b',event.get('name',''),re.I):reasons.append('ancillary_product_not_activity')
    place_key=venue.get('id') or (normalized(venue.get('name')) if miles is not None else event.get('id'))
    return {'id':event.get('id'),'title':event.get('name'),'starts_at':clock,'date':local_date,'venue':venue.get('name'),
        'venue_id':venue.get('id'),'city':(venue.get('city') or {}).get('name'),'address':(venue.get('address') or {}).get('line1'),
        'latitude':a,'longitude':b,'distance_miles':miles,'categories':facets,'url':public_link(event.get('url')),
        'time_zone':dates.get('timezone') or 'UTC',
        'group_key':(normalized(event.get('name')),place_key),'review_reasons':sorted(set(reasons))}


def match_catalog(event,existing):
    exact=[];possible=[]
    for row in existing:
        title=normalized(event['title']);other=normalized(row['title'])
        similarity=SequenceMatcher(None,title,other).ratio()
        if similarity<0.66:continue
        same_venue=bool(normalized(event['venue']) and normalized(event['venue'])==normalized(row['venue']))
        if event['latitude'] is not None and row['latitude'] is not None:
            same_venue=same_venue or distance(event['latitude'],event['longitude'],row['latitude'],row['longitude'])<=0.25
        same_venue=same_venue or bool(event['address'] and normalized(event['address']) in normalized(row['address']) and normalized(event['city'])==normalized(row['city']))
        if not same_venue:continue
        when=event['starts_at'];other_time=row['starts_at']
        same_time=bool(when and other_time and abs((when-other_time).total_seconds())<=900)
        if row['experience_type'] in ('limited_time','ongoing') and event['date']:
            day=datetime.fromisoformat(event['date']).date()
            same_time=(not row['start_date'] or row['start_date']<=day) and (not row['end_date'] or day<=row['end_date'])
        if not same_time:continue
        if title==other:exact.append(str(row['id']))
        else:possible.append(str(row['id']))
    return ('existing',exact) if exact else ('possible_overlap',possible) if possible else ('unmatched',[])


def image_summary(events):
    images=[i for e in events for i in e.get('images',[]) if isinstance(i,dict)]
    variants=Counter((i.get('width'),i.get('height'),i.get('ratio')) for i in images)
    extensions=Counter(Path(urlsplit(i.get('url','')).path).suffix.lower() or 'unspecified' for i in images)
    return {'events_with_image_urls':sum(any(i.get('url') for i in e.get('images',[])) for e in events),
        'events_with_explicit_nonfallback_images':sum(any(i.get('fallback') is False for i in e.get('images',[])) for e in events),
        'image_reference_count':len(images),'image_variants':[{'width':k[0],'height':k[1],'ratio':k[2],'references':v} for k,v in variants.most_common()],
        'url_extension_counts':dict(extensions),'images_with_attribution':sum(bool(i.get('attribution')) for i in images),
        'images_with_license_or_rights_fields':sum(any(i.get(k) for k in ('license','rights','copyright','credit')) for i in images),
        'image_requests':0,'image_urls_saved':False,'visual_type_verified':False,
        'limitation':'No image bytes or MIME checks. Nonfallback metadata does not establish photograph/poster identity or usage permission.'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--run',action='store_true')
    parser.add_argument('--max-requests',type=int,default=5)
    parser.add_argument('--output',default='output/phase3n-ticketmaster-feasibility.json');args=parser.parse_args(argv)
    if not args.run:parser.error('Pass --run for the authorized bounded live assessment; no catalog writes occur')
    if not 1<=args.max_requests<=5:parser.error('Use one to five API requests')
    output=(d.ROOT/args.output).resolve()
    if not output.is_relative_to(d.ROOT) or output.suffix!='.json':raise ValueError('Assessment JSON must stay inside workspace')
    if output.exists():raise RuntimeError('Assessment already exists; do not repeat the live test')
    cfg=d.config();key=cfg.get('TICKETMASTER_API_KEY','').strip().strip('\"\'')
    if not key:raise RuntimeError('Ticketmaster key is not configured')
    secrets=[v for k,v in cfg.items() if v and any(s in k.upper() for s in ('SECRET','PASSWORD','API_KEY','DATABASE_URL'))]+[key]
    envpath=d.ROOT/'.env.local';env_hash=hashlib.sha256(envpath.read_bytes()).digest()
    ignored='.env.local' in (d.ROOT/'.gitignore').read_text(encoding='utf-8').splitlines()
    if not ignored:raise RuntimeError('Local environment file must be ignored before assessment')
    lat=float(cfg.get('EVENT_ORIGIN_LAT',40.76729));lon=float(cfg.get('EVENT_ORIGIN_LON',-74.597766))
    if not -90<=lat<=90 or not -180<=lon<=180:raise ValueError('Invalid configured origin')
    now=datetime.now(timezone.utc).replace(microsecond=0);end=now+timedelta(days=90)
    params={'geoPoint':geohash(lat,lon),'radius':20,'unit':'miles','countryCode':'US',
        'startDateTime':now.isoformat().replace('+00:00','Z'),'endDateTime':end.isoformat().replace('+00:00','Z'),
        'includeTBA':'no','includeTBD':'no','includeTest':'no','sort':'date,asc','size':100}
    client=AssessmentClient(key);events={};reported=None;total_pages=None;success=False
    # A repeatable-read transaction provides a consistent catalog and forbids all writes.
    with d.connect() as conn:
        conn.read_only=True;conn.isolation_level=d.psycopg.IsolationLevel.REPEATABLE_READ
        server=conn.execute("SELECT current_setting('port') AS port,current_setting('data_directory') AS directory,current_setting('transaction_read_only') AS readonly").fetchone()
        if server['port']!='55432' or Path(server['directory']).resolve()!=(d.ROOT/'data/postgres').resolve() or server['readonly']!='on':raise RuntimeError('Read-only workspace PostgreSQL guard failed')
        existing=conn.execute('SELECT id,title,venue,address,city,latitude,longitude,start_date,end_date,starts_at,experience_type FROM events').fetchall()
        before_count=len(existing)
        for page in range(args.max_requests):
            payload=client.page({**params,'page':page})
            if payload is None:break
            success=True;pagination=payload['page'];reported=pagination.get('totalElements');total_pages=pagination.get('totalPages')
            batch=(payload.get('_embedded') or {}).get('events') or []
            for event in batch:
                if event.get('id'):events.setdefault(event['id'],event)
            if not batch or total_pages is None or page+1>=int(total_pages):break
        # Never retain raw responses or credential-bearing _links on disk.
        records=[interpreted(e,lat,lon,now,end) for e in events.values()]
        eligible=[r for r in records if not r['review_reasons']]
        groups=defaultdict(list)
        for event in eligible:
            decision,ids=match_catalog(event,existing);event.update(catalog_match=decision,matched_existing_ids=ids)
            groups[event['group_key']].append(event)
        group_counts=Counter();examples=[]
        for group in groups.values():
            decisions={e['catalog_match'] for e in group}
            decision='existing' if 'existing' in decisions else 'possible_overlap' if 'possible_overlap' in decisions else 'unmatched'
            group_counts[decision]+=1
            example=min(group,key=lambda e:(e['starts_at'],e['id']))
            examples.append({k:example[k] for k in ['title','date','starts_at','venue','city','distance_miles','categories','url','catalog_match']}
                | {'performances_in_sample':len(group),'experience_comparison':decision})
        examples.sort(key=lambda e:(e['experience_comparison']!='unmatched',e['starts_at'],e['title']))
        assert conn.execute('SELECT count(*) AS n FROM events').fetchone()['n']==before_count
        failed=any(q.get('error') for q in client.requests)
        authentication=True if success else False if any(q['status']==401 for q in client.requests) else None
        report={'checked_at':now.isoformat(),'status':('partial' if failed else 'success') if success else 'blocked','authentication_succeeded':authentication,
            'configuration':{'shared_loader':'event_db.config','key_present':True,'env_local_ignored':ignored,'env_local_unchanged':hashlib.sha256(envpath.read_bytes()).digest()==env_hash,'git_repository_present':(d.ROOT/'.git').exists()},
            'search':{'origin':'Mendham NJ','latitude':lat,'longitude':lon,'radius_miles':20,'distance':'existing Haversine straight-line miles','start_utc':params['startDateTime'],'end_utc':params['endDateTime'],'days':90,'classification_filter':None,'page_size':100,'request_limit':args.max_requests},
            'requests':client.requests,'api_requests':len(client.requests),'api_reported_total':reported,'api_reported_pages':total_pages,
            'sample_complete':success and total_pages is not None and sum(q['status']==200 and not q.get('error') for q in client.requests)>=int(total_pages),
            'unique_event_ids_returned':len(records),'coordinate_confirmed_within_radius':sum(r['distance_miles'] is not None and r['distance_miles']<=20 for r in records),
            'eligible_upcoming_nearby_occurrences':len(eligible),'unique_experience_groups':len(groups),
            'occurrence_comparison':dict(Counter(e['catalog_match'] for e in eligible)),
            'experience_comparison':dict(group_counts),'grouping_rule':'same normalized headline + venue identity, retaining distinct performance IDs/dates',
            'matching_rule':'same normalized title + same venue/nearby point/address + start within 15 minutes; looser titles are possible overlap, not counted as confidently new',
            'review_or_exclusion_reasons':dict(Counter(reason for r in records for reason in r['review_reasons'])),
            'field_completeness':{'with_exact_start':sum(bool(r['starts_at']) for r in records),'with_local_date':sum(bool(r['date']) for r in records),
                'with_venue_name':sum(bool(r['venue']) for r in records),'with_venue_address':sum(bool(r['address']) for r in records),
                'with_venue_city':sum(bool(r['city']) for r in records),'with_valid_coordinate_pair':sum(r['latitude'] is not None for r in records)},
            'category_occurrences':dict(Counter(category for e in eligible for category in e['categories'])),
            'category_experience_groups':dict(Counter(category for group in groups.values() for category in {c for e in group for c in e['categories']})),
            'images':image_summary(list(events.values())),'examples':examples[:6],
            'database':{'transaction_read_only':True,'isolation':'repeatable read','catalog_records_compared':before_count,'events_inserted':0,'events_updated':0,'registry_or_user_writes':0},
            'retention':{'raw_responses_saved':False,'authenticated_urls_saved':False,'image_urls_saved':False,'artifact':'aggregate feasibility metrics and six minimal dated examples; not a provider cache or permanent event import'},
            'limitations':['Publisher coordinates, not independent venue surveys.','Unmatched records are potential additions; title variants can defeat comparison.','Grouping conservatively retains different headlines/venue identities; this is not a universal tour identity.','Image URLs and fallback flags do not establish display rights or prove artwork type.'],
            'official_sources':{'discovery':DOC,'api_terms':TERMS,'faq':FAQ,'getting_started':STARTED,'branding':'https://design.ticketmaster.com/','website_terms':'https://legal.ticketmaster.com/terms-of-use/'}}
    safe=clean_output(report,secrets);serialized=json.dumps(safe,indent=2,ensure_ascii=False,default=str)
    if any(secret and secret in serialized for secret in secrets):raise RuntimeError('Sensitive-output guard rejected report')
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(serialized,encoding='utf-8')
    print(d.dump({k:safe[k] for k in ['status','authentication_succeeded','api_requests','unique_event_ids_returned','eligible_upcoming_nearby_occurrences','unique_experience_groups','experience_comparison']}))
    return safe


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps({'status':'stopped','error_type':type(exc).__name__,'message':'Assessment stopped; sensitive exception details suppressed.'}));raise SystemExit(1)
