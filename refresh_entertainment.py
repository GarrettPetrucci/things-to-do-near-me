"""One-shot entertainment refresh. Direct public HTTP only; no research/search services."""
import argparse
from collections import Counter
from datetime import datetime,date,timedelta,timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit,urljoin,urlencode
from urllib.request import Request,build_opener
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
import event_db as d
import prototype as p
from nj_discovery import Page,NoRedirect
from dateutil.parser import parse

CONFIG=d.ROOT/'config/entertainment-sources.json'
CACHE=d.ROOT/'data/entertainment-cache'


class Client:
    def __init__(self,offline=False):self.offline=offline;self.last={};self.requests=[];self.robots={}
    def raw(self,url):
        key=hashlib.sha256(url.encode()).hexdigest()[:24];path=CACHE/(key+'.html');meta=CACHE/(key+'.json')
        if path.exists() and meta.exists():
            info=json.loads(meta.read_text());age=(datetime.now(timezone.utc)-datetime.fromisoformat(info['retrieved_at'])).total_seconds()
            if self.offline or age<3600:
                body=path.read_bytes()
                if hashlib.sha256(body).hexdigest()!=info['sha256']:raise ValueError('Cache hash mismatch')
                return body,info
        if self.offline:raise RuntimeError('No cached response: '+url)
        if len(self.requests)>=40:raise RuntimeError('40 direct request cap reached')
        host=urlsplit(url).netloc;delay=self.robots.get(host,{}).get('delay',2)
        time.sleep(max(0,delay-(time.monotonic()-self.last.get(host,0))));self.last[host]=time.monotonic()
        self.requests.append(url)
        with build_opener(NoRedirect).open(Request(url,headers={'User-Agent':'ThingsToDoNearMe/0.2 (personal local event discovery; not AI training)'}),timeout=20) as response:
            body=response.read(6000001)
            if len(body)>6000000:raise ValueError('6MB response limit')
        CACHE.mkdir(exist_ok=True,parents=True);path.write_bytes(body)
        info={'url':url,'retrieved_at':datetime.now(timezone.utc).isoformat(),'snapshot':str(path.relative_to(d.ROOT)),
              'sha256':hashlib.sha256(body).hexdigest()};d.write(meta,info);return body,info
    def get(self,url,api=False):
        host=urlsplit(url).netloc
        if not api:
            if host not in self.robots:
                body,_=self.raw(urljoin(url,'/robots.txt'));text=body.decode('utf-8',errors='replace')
                parser=RobotFileParser();parser.parse(text.splitlines())
                delays=re.findall(r'(?im)^crawl-delay:\s*(\d+(?:\.\d+)?)',text)
                self.robots[host]={'parser':parser,'text':text,'delay':max([2]+[float(x) for x in delays])}
            rules=self.robots[host]
            if not rules['parser'].can_fetch('ThingsToDoNearMe',url) or not rules['parser'].can_fetch('ChatGPT-User',url) or not p.robot_allowed(rules['text'],url):
                raise RuntimeError('Robots restriction: '+url)
        return self.raw(url)


def page(body):
    try:text=body.decode('utf-8')
    except UnicodeDecodeError:text=body.decode('cp1252',errors='replace')
    return Page(text),text


def category(text):
    for label,pattern in [('comedy',r'comedy|comedian|stand.up|#imomsohard'),('musical',r'\bmusical\b|broadway'),
        ('gaming',r'video.game|esports|\bgaming\b'),('workshop',r'workshop|tasting|\bclass\b'),
        ('exhibition',r'exhibition|on view'),('festival',r'festival|market|pop.up'),('concert',r'concert|orchestra|symphony|\bmusic\b|\bband\b|vocalist|singer'),
        ('seasonal',r'holiday|christmas|winter|light show')]:
        if re.search(pattern,text,re.I):return label
    return 'entertainment'


def range_in_description(text):
    months='January|February|March|April|May|June|July|August|September|October|November|December'
    m=re.search(r'('+months+r')\s+(\d{1,2})(?:,?\s+(20\d\d))?\s*(?:through|[–—-])\s*('+months+r')\s+(\d{1,2}),?\s+(20\d\d)',text,re.I)
    if not m:return None
    start=parse(f'{m[1]} {m[2]} {m[3] or m[6]}').date();end=parse(f'{m[4]} {m[5]} {m[6]}').date()
    if end<start:raise ValueError('Ambiguous cross-year description range')
    return start,end


def census_mayo(client,address):
    url='https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?'+urlencode({'address':address,'benchmark':'Public_AR_Current','format':'json'})
    body,info=client.get(url,api=True);result=json.loads(body)['result'];matches=result['addressMatches']
    normalize=lambda x:re.sub(r'[^A-Z0-9]','',x.upper().replace('STREET','ST'))
    if len(matches)!=1 or normalize(matches[0]['matchedAddress'])!=normalize(address):return None
    match=matches[0]
    return match['coordinates']['y'],match['coordinates']['x'],{'verification':'census_exact_address_range_interpolation_not_rooftop',**info,'matched_address':match['matchedAddress'],'benchmark':result['input']['benchmark']}


def record(node,info,source,url,start=None,client=None):
    desc=p.clean(node.get('description'));name=p.clean(node['name']);loc=node.get('location') or {}
    if isinstance(loc,list):loc=loc[0]
    address=loc.get('address') or {};city=address.get('addressLocality') if isinstance(address,dict) else None
    full=', '.join(str(address[k]) for k in ['streetAddress','addressLocality','addressRegion','postalCode'] if address.get(k)) if isinstance(address,dict) else address
    actual=start or node['startDate'];end=node.get('endDate') if start is None else None
    experience='scheduled';dates=range_in_description(desc or '')
    now=datetime.now(p.NY)
    if dates and dates[1]<now.date():raise ValueError('Description range expired despite future calendar row')
    if source['connector']=='somerset' and desc and re.search(r'Performances will be held October',desc) and str(actual).startswith(str(now.year)+'-11'):
        raise ValueError('November calendar occurrence contradicts October performance description')
    if dates and re.search(r'exhibition|on view',desc or '',re.I):
        experience='limited_time';actual=datetime.combine(dates[0],datetime.min.time(),p.NY);end=None
    event=p.make_event(source['key'],url,name,desc,actual,end,loc.get('name'),full,city,[category(name+' '+(desc or ''))],url,info,
        explicit_status='CANCELLED' if 'Cancelled' in node.get('eventStatus','') else None)
    event['category']=category(name+' '+(desc or ''));event['experience_type']=experience
    event.update(collection_method='automated_connector',source_jsonld=node)
    event['extractor_version']='2_scoped_schedule_and_exhibition_identity'
    if experience=='limited_time':
        event.update(date=dates[0].isoformat(),end_date=dates[1].isoformat(),starts_at=None,ends_at=None,start_time=None,end_time=None)
        event['source_event_id']=re.sub(r'/20\d\d-\d\d-\d\d/?$','/',url)
    event['state']=address.get('addressRegion') if isinstance(address,dict) else None
    if re.search('postponed|rescheduled',name,re.I):event['review_reasons']=['source_explicitly_postponed_unconfirmed_new_date']
    geo=loc.get('geo') or {}
    if geo.get('latitude') is not None and geo.get('longitude') is not None:
        event.update(latitude=float(geo['latitude']),longitude=float(geo['longitude']),coordinates_evidence={
            'verification':'publisher_venue_geo','source_url':info['url'],'snapshot':info['snapshot'],'sha256':info['sha256'],'field':'location.geo'})
    elif source['connector']=='mayo' and full and client:
        coords=census_mayo(client,full)
        if coords:event.update(latitude=coords[0],longitude=coords[1],coordinates_evidence=coords[2])
    return event


def mayo_dates(raw):
    main=raw.split('<div class="share w-pad-top">')[0]
    dates=list(dict.fromkeys(p.clean(s) for s in re.findall(r'<span class="txt">([^<]+@[^<]+)</span>',main)))
    if dates:return dates
    primary=re.search(r'<div class="shows w-pad-htop"><div class="datetime">(.*?)</div>',main,re.S)
    if primary:
        text=p.clean(primary[1])
        if re.search(r'\b(?:am|pm)\b',text,re.I) and '&' not in text:return [text]
    return []


def collect(source,client):
    if source['connector'] not in ('mayo','somerset'):raise RuntimeError('No supported connector registered for '+source['connector'])
    body,info=client.get(source['url']);html,text=page(body);events=[];issues=[]
    policy,_=client.get(source['policy_url']);policytext=p.clean(page(policy)[1])
    if re.search(r'prohibit.{0,100}(?:scrap|robot)|(?:may not|must not).{0,100}(?:scrap|automated means)',policytext,re.I):
        raise RuntimeError('Policy requires review; collection stopped')
    if source['connector']=='mayo':
        links=list(dict.fromkeys(urljoin(source['url'],u) for u,t in html.links if '/shows/' in u and urlsplit(urljoin(source['url'],u)).netloc==urlsplit(source['url']).netloc))[:source['max_details']]
        for url in links:
            try:
                body,meta=client.get(url);detail,raw=page(body)
                dates=mayo_dates(raw)
                nodes=[n for n in detail.nodes() if 'Event' in str(n.get('@type','')) and n.get('name')]
                for node in nodes[:1]:
                    for human in dates:
                        dt=parse(human.replace('@',' '),fuzzy=True).replace(tzinfo=p.NY)
                        e=record(node,meta,source,url,start=dt,client=client)
                        from event_images import extract_reference
                        e['image_reference']=extract_reference(e,raw,meta['url'])
                        e['occurrence_key']=dt.isoformat();e['visible_schedule_evidence']=human
                        events.append(e)
                if not dates or not nodes:issues.append({'url':url,'reason':'missing_visible_schedule_or_structured_event'})
            except (ValueError,RuntimeError,HTTPError) as exc:issues.append({'url':url,'reason':str(exc)})
    else:
        for month in range(source['months']):
            if month:
                next_url=next((urljoin(info['url'],u) for u,t in html.links if re.search(r'/events/month/\d{4}-\d{2}/',u) and u>info['url']),None)
                # Use the explicit calendar-next link, never follow arbitrary event pages.
                current=datetime.now(p.NY);index=current.year*12+current.month-1+month;y,m=divmod(index,12)
                desired=f'/events/month/{y:04d}-{m+1:02d}/'
                next_url=next((urljoin(info['url'],u) for u,t in html.links if desired in u),None)
                if not next_url:break
                body,info=client.get(next_url);html,_=page(body)
            for node in html.nodes():
                if 'Event' not in str(node.get('@type','')) or not node.get('startDate'):continue
                try:events.append(record(node,info,source,node.get('url') or info['url']))
                except (ValueError,KeyError,TypeError) as exc:issues.append({'url':node.get('url'),'reason':str(exc)})
    return events,issues


def sync_registry(conn,cfg):
    for s in cfg['sources']:
        conn.execute('''INSERT INTO sources(publisher,base_url,enabled,source_category,collection_method,access_limitations)
          VALUES(%s,%s,%s,%s,'automated_connector',%s) ON CONFLICT(base_url) DO UPDATE SET
          enabled=excluded.enabled,source_category=excluded.source_category,collection_method=excluded.collection_method,
          access_limitations=excluded.access_limitations''',(s['name'],'https://'+s['publisher'],s['enabled'],s['category'],s['limitations']))
        conn.execute('UPDATE sources SET metadata=metadata || %s::jsonb WHERE base_url=%s',
            (d.Jsonb({'refresh_url':s['url'],'connector':s['connector'],'source_key':s['key']}),'https://'+s['publisher']))


def refresh(conn,offline=False):
    cfg=json.loads(CONFIG.read_text());client=Client(offline);results=[]
    with conn.transaction():d.migrate(conn);sync_registry(conn,cfg)
    for source in cfg['sources']:
        if not source['enabled']:continue
        counts=Counter();issues=[];attempted=datetime.now(timezone.utc)
        sid=conn.execute('SELECT id FROM sources WHERE base_url=%s',('https://'+source['publisher'],)).fetchone()['id'];conn.commit()
        with conn.transaction():run=d.new_run(conn,source['url']);conn.execute('UPDATE ingestion_runs SET source_id=%s WHERE id=%s',(sid,run))
        try:
            rows,issues=collect(source,client);seen=set()
            counts['processed']=len(issues);counts['rejected']=len(issues)
            with conn.transaction():
                conn.execute('SELECT pg_advisory_xact_lock(87213102)')
                for row in rows:
                    counts['processed']+=1
                    try:
                        with conn.transaction():
                            start=d.timestamp(row['starts_at']) if row['starts_at'] else None
                            end=d.timestamp(row['ends_at']) if row['ends_at'] else start
                            if row['experience_type']=='limited_time':past=date.fromisoformat(row['end_date'])<datetime.now(p.NY).date()
                            else:past=end is None or end<=datetime.now(timezone.utc)
                            if past:counts['past_excluded']+=1;counts['rejected']+=1;continue
                            if row['date']>(datetime.now(p.NY)+timedelta(days=cfg['lookahead_days'])).date().isoformat():counts['rejected']+=1;continue
                            if source['connector']=='somerset' and row['experience_type']=='scheduled':row['occurrence_key']=row['starts_at']
                            key=(row['source_event_id'],row.get('occurrence_key',''))
                            if key in seen:counts['duplicates']+=1;continue
                            seen.add(key)
                            normalized=d.normalize(row,d.Evidence())
                            outcome,eid,duplicate=d.upsert(conn,normalized,run);counts[outcome]+=1
                            if duplicate:counts['duplicates']+=1
                            # Automated refreshability applies to this supported connector observation only.
                            conn.execute('''UPDATE event_sources SET collection_method='automated_connector',independently_refreshable=true
                                WHERE source_id=%s AND external_id=%s AND occurrence_key=%s''',(sid,normalized['external_id'],normalized['occurrence_key']))
                    except (ValueError,TypeError,KeyError,d.psycopg.Error) as exc:
                        counts['rejected']+=1;issues.append({'url':row['source_url'],'reason':str(exc).splitlines()[0]})
                d.finish_run(conn,run,counts,issues)
                stats={'status':'success' if rows else 'no_records','counts':dict(counts),'issues':issues}
                conn.execute('UPDATE sources SET last_attempted_refresh=%s,last_successful_refresh=%s,collection_statistics=%s WHERE id=%s',
                    (attempted,datetime.now(timezone.utc),d.Jsonb(stats),sid))
        except Exception as exc:
            stats={'status':'failed','error':str(exc),'counts':dict(counts)}
            with conn.transaction():
                conn.execute("UPDATE ingestion_runs SET status='failed',finished_at=now(),errors=%s WHERE id=%s",(d.Jsonb([stats]),run))
                conn.execute('UPDATE sources SET last_attempted_refresh=%s,collection_statistics=%s WHERE id=%s',(attempted,d.Jsonb(stats),sid))
        results.append({'source':source['key'],**stats})
    return {'checked_at':datetime.now(timezone.utc).isoformat(),'sources':results,'network_requests':len(client.requests)}


def main():
    a=argparse.ArgumentParser();a.add_argument('--offline',action='store_true');args=a.parse_args()
    with d.connect() as conn:report=refresh(conn,args.offline)
    d.write(d.ROOT/'output/entertainment-refresh.json',report);print(json.dumps(report,indent=2,ensure_ascii=True))


if __name__=='__main__':main()
