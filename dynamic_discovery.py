"""Bounded place-first + event-first discovery. No search tools, accounts or model downloads."""
import argparse
from collections import Counter,defaultdict,deque
from datetime import datetime,date,timedelta,timezone
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import re
import socket
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit,urljoin,urlencode,urldefrag,parse_qs
from html import unescape
from urllib.request import Request,build_opener
from urllib.robotparser import RobotFileParser
import uuid
import xml.etree.ElementTree as ET
import event_db as d
import prototype as p
import refresh_entertainment as entertainment
from nj_discovery import Page,NoRedirect
from icalendar import Calendar

CACHE=d.ROOT/'data/dynamic-discovery/cache'
ATTRIBUTION={'credit':'© OpenStreetMap contributors','license':'ODbL 1.0',
 'license_url':'https://opendatacommons.org/licenses/odbl/1-0/','copyright_url':'https://www.openstreetmap.org/copyright'}
OVERPASS='https://overpass-api.de/api/interpreter'


class Budget(Exception):pass


def canonical(url):
    url=str(url or '').strip()
    if url.startswith('www.'):url='https://'+url
    try:
        url=urldefrag(url)[0];s=urlsplit(url)
        if s.scheme not in ('https','http') or not s.hostname or s.username or s.password or s.port not in (None,80,443):return None
    except ValueError:return None
    return s._replace(netloc=s.netloc.lower(),path=s.path or '/').geturl()


def domain(url):return urlsplit(url).netloc.lower().removeprefix('www.')


def distance(lat,lon,a,b):
    x,y=math.radians(lat),math.radians(a)
    h=math.sin((y-x)/2)**2+math.cos(x)*math.cos(y)*math.sin(math.radians(b-lon)/2)**2
    return 3958.7613*2*math.asin(math.sqrt(min(1,h)))


def public_target(url):
    s=urlsplit(url)
    if not canonical(url):raise ValueError('Invalid public URL')
    for entry in socket.getaddrinfo(s.hostname,s.port or (443 if s.scheme=='https' else 80),type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(entry[4][0]).is_global:raise ValueError('Non-public network target refused')


class Client:
    def __init__(self,budget=80,offline=False):self.budget=budget;self.offline=offline;self.log=[];self.rules={};self.last={};self.blocked_hosts=set()
    def raw(self,url,data=None,ttl=86400):
        if getattr(self,'deadline',None) and time.monotonic()>=self.deadline:raise Budget('Discovery wall-clock budget exhausted')
        if urlsplit(url).netloc in self.blocked_hosts:raise RuntimeError('Host stopped after access denial/rate limit')
        key=hashlib.sha256((url+'|'+(data.decode() if data else '')).encode()).hexdigest()
        meta=CACHE/(key+'.json');bodyfile=CACHE/(key+'.body')
        if meta.exists():
            info=json.loads(meta.read_text(encoding='utf-8'));age=(datetime.now(timezone.utc)-datetime.fromisoformat(info['retrieved_at'])).total_seconds()
            if self.offline or age<(ttl if info.get('status')==200 else 7*86400):
                if info.get('status')!=200:
                    if info.get('status') in (403,429):self.blocked_hosts.add(urlsplit(url).netloc)
                    if info.get('redirect') or info.get('status') in (404,410):return b'',info
                    raise RuntimeError('Cached access failure: '+info.get('error','unknown'))
                body=(d.ROOT/info['snapshot']).read_bytes() if info.get('snapshot') else bodyfile.read_bytes()
                if hashlib.sha256(body).hexdigest()!=info['sha256']:raise ValueError('Snapshot hash mismatch')
                return body,info
        if self.offline:raise RuntimeError('No replay snapshot: '+url)
        if len(self.log)>=self.budget:raise Budget('Network request budget exhausted')
        public_target(url);host=urlsplit(url).netloc;delay=self.rules.get(host,{}).get('delay',2)
        if delay>30:raise RuntimeError('Crawl delay exceeds bounded run; manual review needed')
        time.sleep(max(0,delay-(time.monotonic()-self.last.get(host,0))));self.last[host]=time.monotonic()
        info={'url':url,'retrieved_at':datetime.now(timezone.utc).isoformat()};self.log.append(info)
        try:
            opener=getattr(self,'public_opener',None) or build_opener(NoRedirect)
            with opener.open(Request(url,data=data,headers={'User-Agent':'ThingsToDoNearMe/0.3 (local personal discovery; no AI training)'}),timeout=30 if url==OVERPASS else 12) as response:
                body=response.read(12_000_001)
                if len(body)>12_000_000:raise ValueError('12 MB response cap')
                sha=hashlib.sha256(body).hexdigest()
                directory=CACHE/'evidence';directory.mkdir(exist_ok=True,parents=True)
                snapshot=directory/(key[:16]+'-'+sha+'.body')
                info.update(status=response.status,content_type=response.headers.get('Content-Type'),snapshot=str(snapshot.relative_to(d.ROOT)),sha256=sha)
                snapshot.write_bytes(body);d.write(snapshot.with_suffix('.json'),info)
        except HTTPError as exc:
            info.update(status=exc.code,error=str(exc))
            if exc.code in (403,429):self.blocked_hosts.add(host)
            if exc.code in (301,302,303,307,308):info['redirect']=canonical(urljoin(url,exc.headers.get('Location','')))
            d.write(meta,info)
            if not info.get('redirect') and exc.code not in (404,410):raise RuntimeError(f'HTTP {exc.code}: {url}') from None
            return b'',info
        except (OSError,ValueError) as exc:
            info.update(status=None,error=str(exc));d.write(meta,info);raise RuntimeError(str(exc)) from None
        d.write(meta,info);return body,info
    def get(self,url,redirects=1):
        url=canonical(url)
        if not url:raise ValueError('Invalid URL')
        if getattr(self,'expand_network',False):
            if not hasattr(self,'inspected_pages'):self.inspected_pages=set()
            if url not in self.inspected_pages and len(self.inspected_pages)>=40:raise Budget('40 source-page cap reached')
            self.inspected_pages.add(url)
        host=urlsplit(url).netloc
        if host not in self.rules:
            robots_url=urljoin(url,'/robots.txt');body,meta=self.raw(robots_url)
            if meta.get('redirect'):body,meta=self.raw(meta['redirect'])
            if meta.get('status') not in (200,404,410):raise RuntimeError('Robots unavailable')
            text=body.decode('utf-8',errors='replace');rp=RobotFileParser();rp.parse(text.splitlines())
            delays=re.findall(r'(?im)^crawl-delay:\s*(\d+(?:\.\d+)?)',text)
            self.rules[host]={'parser':rp,'text':text,'delay':max([2]+list(map(float,delays)))}
        rules=self.rules[host]
        if not rules['parser'].can_fetch('ThingsToDoNearMe',url) or not rules['parser'].can_fetch('ChatGPT-User',url) or not p.robot_allowed(rules['text'],url):
            raise RuntimeError('Robots denied: '+url)
        body,meta=self.raw(url)
        if meta.get('redirect'):
            if redirects<=0:raise RuntimeError('Redirect depth cap')
            return self.get(meta['redirect'],redirects-1)
        if meta.get('status')!=200:raise RuntimeError('Page unavailable')
        return body,meta


def osm_query(lat,lon,radius):
    meters=radius*1609.344
    return f'[out:json][timeout:25];(nwr(around:{meters:.2f},{lat},{lon})["name"]["website"];nwr(around:{meters:.2f},{lat},{lon})["name"]["contact:website"];);out center tags;'


def places(payload,lat,lon,radius):
    rows=[]
    for item in payload.get('elements',[]):
        tags=item.get('tags',{});pos=item if item['type']=='node' else item.get('center',{})
        if 'lat' not in pos or 'lon' not in pos:continue
        dist=distance(lat,lon,pos['lat'],pos['lon'])
        website=canonical(tags.get('website') or tags.get('contact:website'))
        if dist>radius or not website:continue
        bucket=next((k+':'+tags[k] for k in ('tourism','leisure','amenity','craft','shop','landuse') if tags.get(k)),'other')
        rows.append({'external_id':item['type']+'/'+str(item['id']),'name':tags['name'],'latitude':pos['lat'],'longitude':pos['lon'],
            'precision':'mapped_node' if item['type']=='node' else 'bounding_box_center_not_entrance','website':website,
            'tags':tags,'bucket':bucket,'distance':dist})
    # Round robin among OSM tag families; no category or venue-name whitelist.
    buckets=defaultdict(list)
    for row in rows:buckets[row['bucket']].append(row)
    for bucket in buckets.values():bucket.sort(key=lambda r:(r['distance'],r['external_id']))
    output=[]
    while any(buckets.values()):
        for key in sorted(buckets):
            if buckets[key]:output.append(buckets[key].pop(0))
    return output


def event_first(conn,event_urls=None):
    candidates={}
    rows=conn.execute('''SELECT DISTINCT ON(es.event_id) o.record,es.original_url,o.observed_at FROM source_observations o
        JOIN event_sources es ON es.id=o.event_source_id JOIN sources s ON s.id=es.source_id
        WHERE s.enabled AND es.collection_method='automated_connector' ORDER BY es.event_id,o.observed_at DESC''').fetchall()
    def walk(value):
        if isinstance(value,dict):
            yield value
            for v in value.values():yield from walk(v)
        elif isinstance(value,list):
            for v in value:yield from walk(v)
    for r in rows:
        if event_urls is not None and r['original_url'] not in event_urls:continue
        for node in walk(r['record'].get('source_jsonld') or {}):
            kind=str(node.get('@type',''))
            urls=[node.get('sameAs')]
            if any(x in kind for x in ('Organization','Person')):urls.append(node.get('url'))
            for value in urls:
                values=value if isinstance(value,list) else [value]
                for value in values:
                    url=canonical(value)
                    if url and domain(url)!=domain(r['original_url']):
                        candidates.setdefault(url,{'url':url,'name':p.clean(node.get('name')),'method':'event_first_publisher_metadata_link',
                            'category':kind or 'organizer','evidence':{'event_url':r['original_url'],'linked_field':'source_jsonld.sameAs_or_organizer.url','observed_at':r['observed_at'].isoformat()},'place':None})
    return sorted(candidates.values(),key=lambda c:hashlib.sha256(c['url'].encode()).hexdigest())


def parse_nodes(body,meta,*,scoped_event_cards=False):
    """All structured events from an inspected page; no inventory quota."""
    text=body.decode('utf-8-sig',errors='replace');nodes=[];issues=[]
    from event_calendars import feed_nodes
    feed=feed_nodes(body,meta)
    if feed is not None:return feed
    if text.lstrip().startswith(('{','[')):
        def walk(value):
            if isinstance(value,dict):
                if 'Event' in str(value.get('@type','')) and value.get('name'):yield value
                for child in value.values():yield from walk(child)
            elif isinstance(value,list):
                for child in value:yield from walk(child)
        try:return list(walk(json.loads(text))),[],[]
        except ValueError:return [],[],['Malformed structured JSON']
    if 'BEGIN:VCALENDAR' in text[:300]:
        for vevent in Calendar.from_ical(text.replace('\r\r\n','\r\n')).walk('VEVENT'):
            if any(k in vevent for k in ('RRULE','RDATE','EXDATE')):
                issues.append('Unsupported recurrence rule retained for review, not guessed');continue
            start=vevent.decoded('DTSTART') if 'DTSTART' in vevent else None
            if start is None:continue
            end=vevent.decoded('DTEND') if 'DTEND' in vevent else None
            nodes.append({'@type':'Event','name':str(vevent.get('SUMMARY','')),'startDate':start.isoformat(),'endDate':end.isoformat() if end else None,
                'description':str(vevent.get('DESCRIPTION','')),'url':canonical(vevent.get('URL')) or meta['url'],
                'location':{'name':str(vevent.get('LOCATION',''))},'_uid':str(vevent.get('UID','')),
                '_all_day':not isinstance(start,datetime),'_recurrence_id':str(vevent.get('RECURRENCE-ID','')),
                'eventStatus':'EventCancelled' if str(vevent.get('STATUS',''))=='CANCELLED' else 'EventScheduled'})
        return nodes,[],issues
    if '<urlset' in text[:1000] or '<sitemapindex' in text[:1000]:
        try:
            root=ET.fromstring(text)
            return [],[(n.text,'sitemap entry') for n in root.iter() if n.tag.split('}')[-1]=='loc' and n.text],[]
        except ET.ParseError:return [],[],['Malformed sitemap XML']
    page=Page(text)
    nodes=[node for node in page.nodes() if 'Event' in str(node.get('@type','')) and node.get('name')]
    maps=[]
    if scoped_event_cards and 'eventlist-title' in text:
        from event_calendars import embedded_site_maps,exact_site_map
        maps=embedded_site_maps(text)
    # Squarespace's scoped article markup includes explicit UTC calendar dates even when JSON-LD is absent.
    # Parse every article; related/global headings are not used as event titles.
    for article in re.findall(r'<article\b.*?</article>',text,re.S):
        title=re.search(r'<h\d[^>]*class="eventlist-title"[^>]*>\s*<a[^>]*>(.*?)</a>',article,re.S)
        href=re.search(r'<a[^>]*href="([^"]+)"[^>]*class="eventlist-title-link"',article)
        calendar=next((unescape(u) for u in re.findall(r'href="([^"]+)"',article) if 'calendar/event?' in u),None)
        if not title or not href or not calendar:continue
        intervals=parse_qs(urlsplit(calendar).query).get('dates',[])
        if not intervals:continue
        try:
            values=intervals[0].split('/')
            start=datetime.strptime(values[0],'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            end=datetime.strptime(values[1],'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc) if len(values)>1 else None
        except ValueError:continue
        locmatch=re.search(r'eventlist-meta-address[^>]*>(.*?)</li>',article,re.S)
        address=parse_qs(urlsplit(calendar).query).get('location',[None])[0]
        description=re.search(r'<div class="eventlist-description">(.*)',article,re.S)
        if scoped_event_cards and not description:
            description=re.search(r'<div class="eventlist-excerpt">(.*?)</div>',article,re.S)
        desc=(p.clean(re.sub(r'<(style|script)\b.*?</\1>',' ',description[1],flags=re.S|re.I)) or '').split('View Event')[0].strip() if description else None
        event={'@type':'Event','name':p.clean(title[1]),'url':urljoin(meta['url'],unescape(href[1])),
            'startDate':start.isoformat(),'endDate':end.isoformat() if end else None,'description':desc,
            'location':{'name':p.clean(locmatch[1]).replace('(map)','').strip() if locmatch else None,'address':address},
            '_extraction':'scoped_html_article_with_explicit_utc_calendar_dates'}
        if scoped_event_cards:
            if maps and (matched:=exact_site_map(event['location']['name'],address,maps)):
                (lat,lon),location=matched
                event['_matched_site_map']=location
                event['location']['geo']={'latitude':lat,'longitude':lon}
                if components:=re.fullmatch(r'(.+),\s*([A-Z]{2}),\s*(\d{5}(?:-\d{4})?)',location['addressLine2']):
                    event['location']['address']={'streetAddress':location['addressLine1'],'addressLocality':components[1],
                        'addressRegion':components[2],'postalCode':components[3],'addressCountry':location['addressCountry']}
            artwork=re.search(r'<img\b[^>]*\bdata-image="([^"]+)"[^>]*\balt="([^"]+)"',article)
            if artwork and p.clean(artwork[2])==event['name']:
                event['image']=urljoin(meta['url'],unescape(artwork[1]))
                event['_scoped_card_image_page']=meta['url']
        nodes.append(event)
    # RSS publish timestamps are never used as event dates.
    if not nodes and text.lstrip().startswith('<?xml'):
        try:
            root=ET.fromstring(text)
            for item in root.findall('.//item'):
                fields={x.tag.rsplit('}',1)[-1].lower():x.text for x in item}
                if fields.get('dtstart'):
                    nodes.append({'@type':'Event','name':fields.get('title'),'startDate':fields['dtstart'],'endDate':fields.get('dtend'),
                        'description':fields.get('description'),'url':fields.get('link'),'location':{'name':fields.get('location')}})
        except ET.ParseError:issues.append('Malformed XML feed')
    from event_calendars import alternate_feeds
    return nodes,[(urljoin(meta['url'],u),t) for u,t in page.links if canonical(urljoin(meta['url'],u))]+alternate_feeds(body,meta),issues


def permission_gate(client,body,meta):
    _,links,_=parse_nodes(body,meta)
    policy=next((u for u,t in links if domain(u)==domain(meta['url']) and re.search(r'terms|conditions|/legal',u,re.I)),None)
    if policy:
        data,proof=client.get(policy);text=p.clean(re.sub(r'<(script|style)\b.*?</\1>',' ',data.decode(errors='replace'),flags=re.S|re.I))
        mentions=[text[max(0,m.start()-180):m.end()+250] for m in re.finditer(r'scrap|spider|automated means|data mining|robots?',text,re.I)]
        if mentions:raise RuntimeError('Terms automation language needs manual permission review: '+policy)
        return {'status':'robots_and_linked_terms_checked_no_prohibition_found','policy_evidence':proof}
    return {'status':'public_robots_allowed_no_linked_terms_found','limitation':'Not an asserted redistribution license; attributed local personal collection only'}


def make_record(node,meta,candidate):
    if re.search(r'gift (?:cards?|certificates?)|^membership\b',p.clean(node.get('name')) or '',re.I):
        raise ValueError('Merchandise/membership is not evidence of an experience')
    if not node.get('startDate'):raise ValueError('No event date: venue metadata is not proof of an event')
    location=node.get('location') or {};location=location[0] if isinstance(location,list) and location else location
    if isinstance(location,str):location={'name':location}
    if not isinstance(location,dict):raise ValueError('Unknown location structure')
    address=location.get('address') or {};city=address.get('addressLocality') if isinstance(address,dict) else None
    full=', '.join(str(address[k]) for k in ['streetAddress','addressLocality','addressRegion','postalCode'] if address.get(k)) if isinstance(address,dict) else address
    start=node['startDate'];end=node.get('endDate');flags=[]
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(start)):
        start=date.fromisoformat(start)
        if end and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(end)):end=date.fromisoformat(end)
    # Offset-free clocks require geographic timezone evidence; don't assume it from the server timezone.
    if 'T' in str(start) and datetime.fromisoformat(start.replace('Z','+00:00')).tzinfo is None:
        if not isinstance(address,dict) or address.get('addressRegion') not in ('NJ','NY','New Jersey','New York'):
            raise ValueError('Naive event timestamp has no verified local timezone')
    url=canonical(node.get('url')) or meta['url']
    identity=node.get('_uid') or node.get('@id')
    if not identity:
        identity=url if url!=meta['url'] else url+'#activity-'+d.digest([p.clean(node['name']),location.get('name'),full])[:24]
    row=p.make_event('dynamic_discovery',identity,node['name'],node.get('description'),
        start,end,location.get('name'),full,city,[entertainment.category(p.clean(node['name'])+' '+(p.clean(node.get('description')) or ''))],url,meta,
        explicit_status='CANCELLED' if 'Cancel' in node.get('eventStatus','') else None,flags=flags,all_day=node.get('_all_day',False))
    row.update(collection_method='automated_connector',discovery_method=candidate['method'],source_jsonld=node,
               discovery_parent=candidate['url'],discovery_evidence=candidate['evidence'],state=address.get('addressRegion') if isinstance(address,dict) else None)
    if domain(url)!=domain(meta['url']):
        row['official_event_url']=url;row['source_url']=meta['url']
    row['occurrence_key']=node.get('_recurrence_id') or row['starts_at'] or row['date'] or ''
    geo=location.get('geo') or {}
    if not isinstance(geo,dict):raise ValueError('Unsupported event coordinate structure')
    if geo.get('latitude') is not None and geo.get('longitude') is not None:
        row.update(latitude=float(geo['latitude']),longitude=float(geo['longitude']),coordinates_evidence={**meta,'verification':'publisher_event_location_geo','field':'location.geo'})
        if node.get('_matched_site_map'):
            row['coordinates_evidence']={**{key:meta[key] for key in ('url','snapshot','sha256')},
                'verification':'publisher_map_exact_event_venue_address',
                'field':'same-page map component and event-specific calendar location','matched_map':node['_matched_site_map']}
    else:
        place=candidate.get('place')
        # OSM website tags are leads, not verified source/venue relationships.
        # Their points are inherited only by the shared verified-venue resolver.
        if place and place['precision']=='publisher_venue_point' and isinstance(address,dict):
            tags=place['tags'];street=' '.join([tags.get('addr:housenumber') or '',tags.get('addr:street') or '']).strip()
            norm=lambda s:re.sub(r'\W+','',str(s).casefold())
            if street and (tags.get('addr:housenumber') or place['precision']=='publisher_venue_point') and norm(street)==norm(address.get('streetAddress')) and norm(tags.get('addr:city'))==norm(city) and city:
                row.update(latitude=place['latitude'],longitude=place['longitude'],coordinates_evidence={
                    'verification':place['precision']+'_exact_street_and_city_match',
                    'place_evidence':place.get('publisher_evidence') or {'osm_id':place['external_id'],'attribution':ATTRIBUTION},
                    'discovery_evidence':candidate['evidence']})
    # Non-dated ongoing venue availability is deliberately not inferred from business tags/hours.
    desc=p.clean(node.get('description')) or '';period=entertainment.range_in_description(desc)
    if period and period[1]<datetime.now(p.NY).date():raise ValueError('Expired description range conflicts with schedule')
    if period and re.search(r'exhibition|on view',desc,re.I):
        row.update(experience_type='limited_time',date=period[0].isoformat(),end_date=period[1].isoformat(),
                   starts_at=None,ends_at=None,start_time=None,end_time=None,occurrence_key='')
        row['source_event_id']=re.sub(r'/20\d\d-\d\d-\d\d/?$','/',url)
    reviews=list(node.get('_review_reasons') or [])
    if re.search('postponed|rescheduled',row['name'],re.I):reviews.append('explicit_postponement_needs_schedule_review')
    if re.search('Online|Mixed',str(node.get('eventAttendanceMode',''))) or re.search(r'\b(?:online|virtual|off[- ]site)\b',row['name'],re.I):reviews.append('online_or_offsite_attendance_needs_review')
    if reviews:row['review_reasons']=sorted(set(reviews))
    return row


def inspect_candidate(client,candidate):
    body,meta=client.get(candidate['url']);permission=permission_gate(client,body,meta)
    pages=[(body,meta)];nodes,links,issues=parse_nodes(body,meta)
    from event_calendars import advertised_api,collect as calendar_collect
    api=advertised_api(body,meta)
    if api:
        try:
            calendar_pages,problems=calendar_collect(client,api,candidate.get('calendar_window'))
            pages=calendar_pages+pages;issues.extend(problems)
        except Budget:raise
        except (ValueError,RuntimeError,OSError) as exc:
            if domain(meta['url']) in getattr(client,'blocked_hosts',set()) or re.search(r'403|429|Robots denied|Terms automation',str(exc),re.I):raise
            issues.append({'advertised_calendar_api':api,'reason':str(exc)})
    calendar_links=[]
    for u,t in links:
        if domain(u)!=domain(meta['url']):continue
        if re.search(r'event|calendar|schedule|workshop|experience|activit|what.s.on|\.ics(?:\?|$)|/feed|rss|ical|atom',u+' '+str(t),re.I) and u not in [meta['url'],candidate['url']]:
            calendar_links.append(u)
    if getattr(client,'expand_network',False) and not calendar_links and not nodes:
        # One robots-advertised sitemap; never recursively traverse sitemap indexes.
        robots=client.rules.get(urlsplit(meta['url']).netloc,{}).get('text','')
        sitemap=next((u.strip() for u in re.findall(r'(?im)^sitemap:\s*(\S+)',robots) if domain(u)==domain(meta['url'])),None)
        if sitemap:
            try:
                b,m=client.get(sitemap)
                calendar_links.extend(u for u,t in parse_nodes(b,m)[1] if domain(u)==domain(meta['url']) and re.search(r'event|calendar|experience|activit',u,re.I))
            except Budget:raise
            except (RuntimeError,OSError,ValueError) as exc:issues.append({'sitemap':str(exc)})
        if not calendar_links and getattr(client,'ai_calendars',False):
            from source_network import select_calendar_ai
            calendar_links=select_calendar_ai(client,[(u,t) for u,t in links if domain(u)==domain(meta['url'])])
    # Depth one: two links maximum, but retain every valid event on each inspected page.
    for url in ([] if api else list(dict.fromkeys(calendar_links))[:2]):
        try:
            b,m=client.get(url);permission_gate(client,b,m);pages.append((b,m))
        except Budget:
            issues.append('Budget reached while following calendar links; retaining inspected pages');break
        except (ValueError,RuntimeError,OSError) as exc:issues.append({'url':url,'error':str(exc)})
    rows=[];seen=set()
    if getattr(client,'expand_network',False):
        from source_network import links_from_page
        for b,m in pages:client.frontier.extend(links_from_page(b,m,candidate.get('depth',0)))
    for body,meta in pages:
        stored_nodes=getattr(client,'calendar_nodes',{}).get(meta.get('sha256'))
        events,_,problems=(stored_nodes,[],[]) if stored_nodes is not None else parse_nodes(
            body,meta,scoped_event_cards=bool(candidate.get('scoped_event_cards')))
        issues.extend(problems)
        for node in events:
            try:
                # Known directories keep their proven identity and source-quality rules.
                configured=next((s for s in json.loads(entertainment.CONFIG.read_text(encoding='utf-8'))['sources']
                    if s['enabled'] and domain(meta['url'])==s['publisher'] and s['connector']=='somerset'),None)
                if configured:
                    validated=entertainment.record(node,meta,configured,canonical(node.get('url')) or meta['url'])
                    row=validated if validated['experience_type']=='limited_time' else make_record(node,meta,candidate)
                    row['occurrence_key']=row['starts_at'] if row.get('experience_type','scheduled')=='scheduled' else ''
                    row['discovery_method']=candidate['method']
                else:row=make_record(node,meta,candidate)
                if node.get('_review_reasons'):row['review_reasons']=sorted(set((row.get('review_reasons') or [])+node['_review_reasons']))
                from event_images import extract_reference
                row['image_reference']=extract_reference(row,body.decode('utf-8',errors='replace'),meta['url'])
                from event_images import reference_evidence
                row['image_reference']=reference_evidence(row)
                if candidate.get('place') and candidate['place']['precision']=='mapped_node':row['source_permission']=permission
                # JSON-LD and ICS can describe the same permalink/performance with different upstream IDs.
                # Keep one representation per inspected source; do not alternate canonical facts on replay.
                identity=row['source_event_id'] if row.get('experience_type')=='limited_time' else canonical(node.get('url')) or row['source_event_id']
                key=(identity,row['occurrence_key'])
                if key not in seen:rows.append(row);seen.add(key)
            except (ValueError,KeyError,TypeError) as exc:issues.append({'name':node.get('name'),'reason':str(exc)})
    return rows,permission,issues,[m['url'] for b,m in pages]


def register_plan(conn,plan,osm_meta):
    for candidate in plan:
        place=candidate.get('place');pid=None
        if place:
            pid=conn.execute('''INSERT INTO discovered_places(provider,external_id,name,latitude,longitude,coordinate_precision,official_website,tags,provenance,discovered_at,last_checked_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now()) ON CONFLICT(provider,external_id)
                DO UPDATE SET tags=excluded.tags,official_website=excluded.official_website RETURNING id''',
                ('publisher_structured_data' if place['precision']=='publisher_venue_point' else 'OpenStreetMap',place['external_id'],place['name'],place['latitude'],place['longitude'],place['precision'],place['website'],
                 d.Jsonb(place['tags']),d.Jsonb(place.get('publisher_evidence') or {'attribution':ATTRIBUTION,'response':osm_meta}))).fetchone()['id']
        conn.execute('''INSERT INTO discovery_candidates(canonical_url,place_id,name,source_category,discovery_method,discovered_from)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(canonical_url) DO NOTHING''',
            (candidate['url'],pid,candidate.get('name'),candidate['category'],candidate['method'],d.Jsonb(candidate['evidence'])))


def create_plan(conn,client,args,diagnostics):
    if getattr(args,'location_aware',False):
        from geographic_discovery import plan
        return plan(conn,client,args,diagnostics)
    if getattr(args,'event_first',False):
        from source_network import event_first_plan
        return event_first_plan(conn,args,diagnostics)
    if getattr(args,'deferred_only',False):
        from source_network import deferred_plan
        return deferred_plan(conn,args,diagnostics)
    if getattr(args,'osm_extract',None):
        from local_osm import plan
        return plan(conn,args,diagnostics)
    known={domain(r['base_url']) for r in conn.execute('SELECT base_url FROM sources').fetchall()}
    prior={r['canonical_url']:r for r in conn.execute('SELECT canonical_url,state,last_attempted_at FROM discovery_candidates').fetchall()}
    active=[]
    for row in conn.execute("SELECT canonical_url,name,source_category,discovery_method,discovered_from,place_id FROM discovery_candidates WHERE state='active' ORDER BY last_attempted_at NULLS FIRST,id").fetchall():
        place=None
        if row['place_id']:
            saved=conn.execute('SELECT * FROM discovered_places WHERE id=%s',(row['place_id'],)).fetchone()
            place={'external_id':saved['external_id'],'name':saved['name'],'latitude':saved['latitude'],'longitude':saved['longitude'],
                   'precision':saved['coordinate_precision'],'website':saved['official_website'],'tags':saved['tags']}
        active.append({'url':row['canonical_url'],'name':row['name'],'category':row['source_category'],'method':row['discovery_method'],'evidence':row['discovered_from'],'place':place})
    from source_network import rank_candidates
    for c in active:
        c['yield']=conn.execute('SELECT diagnostics FROM discovery_candidates WHERE canonical_url=%s',(c['url'],)).fetchone()['diagnostics'].get('yield')
    active=rank_candidates(active)
    if args.refresh_only:return active[:args.max_candidates],None
    pool=[];osm_meta=None
    try:
        if args.expand_network:raise RuntimeError('V2 defers previously failing Overpass; uses permitted publisher directory places instead')
        query=osm_query(args.lat,args.lon,args.radius);body,osm_meta=client.raw(OVERPASS,urlencode({'data':query}).encode())
        payload=json.loads(body)
        if payload.get('remark'):raise RuntimeError('Overpass returned a partial/error result: '+payload['remark'])
        locations=places(payload,args.lat,args.lon,args.radius)
        diagnostics['osm_returned_elements']=len(payload.get('elements',[]));diagnostics['osm_website_places_in_radius']=len(locations)
        for location in locations:
            pool.append({'url':location['website'],'name':location['name'],'category':location['bucket'],'method':'place_first_osm_website_tag',
                'evidence':{'osm_id':location['external_id'],'source_url':'https://www.openstreetmap.org/'+location['external_id'],
                    'response':osm_meta,'attribution':ATTRIBUTION},'place':location})
    except (RuntimeError,OSError,ValueError) as exc:diagnostics['osm_blocker']=str(exc)
    event_pool=event_first(conn);diagnostics['event_first_link_candidates']=len(event_pool)
    if args.expand_network:
        from source_network import cached_frontier,diverse
        network=cached_frontier(conn)
        diagnostics['publisher_network_links']=len(network)
        plan=[];seen=set();host_counts=Counter();type_counts=Counter()
        blocked={domain(u) for u,r in prior.items() if r['state']=='disabled'}
        disabled_publishers={domain(r['base_url']) for r in conn.execute('SELECT base_url FROM sources WHERE NOT enabled').fetchall()}
        # Persisted uninspected frontier entries join fresh snapshot links; do not revisit old pending/failed records.
        uninspected=conn.execute("SELECT canonical_url,name,source_category,discovery_method,discovered_from FROM discovery_candidates WHERE last_attempted_at IS NULL").fetchall()
        network.extend({'url':r['canonical_url'],'name':r['name'],'category':r['source_category'],'method':r['discovery_method'],
            'evidence':r['discovered_from'],'depth':r['discovered_from'].get('depth',1),'place':None} for r in uninspected)
        for c in diverse(network+event_pool):
            u=c['url'];host=domain(u)
            internal=bool(re.search(r'/venue[s]?/|/organizer[s]?/',u,re.I))
            if u in seen or u in prior and prior[u]['last_attempted_at'] is not None:continue
            if host in blocked or host in disabled_publishers or host in known and not internal:continue
            if host_counts[host]>= (3 if internal else 1):continue
            # Leave room for concrete directory places and their outward links instead of all artist promo sites.
            if c['category']=='contextual_link' and type_counts['contextual_link']>=6:continue
            seen.add(u);host_counts[host]+=1;type_counts[c['category']]+=1;plan.append(c)
            if len(plan)>=args.max_candidates:break
        return plan,None
    # Alternate geographic and event-led candidates to avoid one path exhausting the run.
    queues=[deque(pool),deque(event_pool)];plan=active[:max(1,args.max_candidates//2)];used={c['url'] for c in plan};seen_hosts={domain(c['url']) for c in plan}
    while any(queues) and len(plan)<args.max_candidates:
        for queue in queues:
            if not queue or len(plan)>=args.max_candidates:continue
            c=queue.popleft();u=c['url'];host=domain(u)
            if host in known or host in seen_hosts or u in used:continue
            if u in prior:
                status=prior[u]
                if status['state']=='disabled':continue
                if status['state']=='failed' and status['last_attempted_at'] and datetime.now(timezone.utc)-status['last_attempted_at']<timedelta(days=7):continue
            used.add(u);seen_hosts.add(host);plan.append(c)
    # Established dynamic sources are refreshed on later runs, within the same site budget.
    if not plan:plan=active[:args.max_candidates]
    return plan,osm_meta


def stop_reason(client,args):
    if len(client.log)>=args.max_requests:return 'network_budget'
    if time.monotonic()>=client.deadline:return 'wall_clock_budget'
    if getattr(client,'expand_network',False) and len(getattr(client,'inspected_pages',[]))>=40:return 'source_page_budget'
    return None


def execute(args):
    if getattr(args,'location_aware',False):
        from source_onboarding import PublicClient
        client=PublicClient(args.max_requests,offline=bool(args.replay))
    else:client=Client(args.max_requests,offline=bool(args.replay))
    diagnostics={};run_uuid=uuid.uuid4()
    client.deadline=time.monotonic()+args.max_seconds
    client.expand_network=args.expand_network or bool(args.osm_extract);client.frontier=[];client.ai_calendars=args.ai_calendars
    original_hashes={f:hashlib.sha256((d.ROOT/f).read_bytes()).hexdigest() for f in d.INPUTS}
    with d.connect() as conn:
        d.migrate(conn)
        if args.replay:
            previous=json.loads(Path(args.replay).read_text(encoding='utf-8'));plan=previous['plan'];osm_meta=previous.get('osm_evidence')
            args.lat,args.lon,args.radius=previous['origin']['latitude'],previous['origin']['longitude'],previous['origin']['radius_miles']
        else:plan,osm_meta=create_plan(conn,client,args,diagnostics)
        before_sources={r['base_url'] for r in conn.execute('SELECT base_url FROM sources').fetchall()}
        before_candidates={r['canonical_url'] for r in conn.execute('SELECT canonical_url FROM discovery_candidates').fetchall()}
        register_plan(conn,plan,osm_meta);conn.commit()
        counts=Counter();source_results=[];accepted=[];review=[]
        protected=set()
        if getattr(args,'event_first',False):
            from refresh_all import protected_urls
            protected=protected_urls(conn)
        for candidate in plan:
            reason=stop_reason(client,args)
            if reason:
                diagnostics['stopped']=reason;break
            counts['candidates_inspected']+=1
            url=candidate['url'];host=domain(url)
            current=conn.execute('SELECT * FROM discovery_candidates WHERE canonical_url=%s',(url,)).fetchone();conn.commit()
            stats=Counter();issues=[];permission={'status':'unchecked'};pages=[];state='pending';deferred=False;event_ids=set()
            try:
                if any(host==h or host.endswith('.'+h) for h in ('facebook.com','instagram.com','linkedin.com','twitter.com','youtube.com','x.com')):
                    raise RuntimeError('Social/login-dependent source not collected')
                rows,permission,issues,pages=inspect_candidate(client,candidate)
                if getattr(args,'event_first',False) and candidate.get('depth',0)==0:
                    from source_network import organizer_links
                    client.frontier.extend(organizer_links(rows))
                if args.registry_only:
                    stats['awaiting_source_review']=len(rows)
                    rows=[]
                    issues.append('Registry-only discovery: source requires review before activation or event ingestion')
                if rows:state='active'
                else:issues.append('No supported event records on the bounded inspected pages')
                with conn.transaction():
                    conn.execute('SELECT pg_advisory_xact_lock(87213102)')
                    ingestion_id=d.new_run(conn,'dynamic:'+url,{'discovery_cycle':str(run_uuid),'method':candidate['method']})
                    for row in rows:
                        stats['event_candidates']+=1
                        if canonical(row['source_url']).rstrip('/') in protected:
                            stats['existing_quality_hold']+=1;continue
                        try:
                            with conn.transaction():
                                # Publisher date-only/offset problems stay explicit; no event quota.
                                normalized=d.normalize(row,d.Evidence())
                                from venue_resolution import enrich_record
                                normalized,_=enrich_record(conn,normalized)
                                facts=normalized['facts'];now=datetime.now(timezone.utc)
                                if facts['status']=='canceled':stats['canceled']+=1;continue
                                if facts['experience_type']=='limited_time':past=date.fromisoformat(facts['end_date'])<now.astimezone(p.NY).date()
                                else:past=normalized['facts']['ends_at'] and d.timestamp(facts['ends_at'])<=now
                                if not facts['ends_at'] and facts['starts_at']:past=d.timestamp(facts['starts_at'])<=now
                                if past:stats['expired']+=1;continue
                                existing=conn.execute('SELECT enabled FROM sources WHERE base_url=%s',(normalized['base_url'],)).fetchone()
                                if existing and not existing['enabled']:
                                    stats['retired_or_disabled_publisher']+=1;continue
                                result,eid,duplicate=d.upsert(conn,normalized,ingestion_id,update_images=not (getattr(args,'event_first',False) or getattr(args,'location_aware',False)));stats[result]+=1
                                if getattr(args,'location_aware',False):
                                    try:
                                        with conn.transaction():
                                            from event_images import store
                                            store(conn,eid,row)
                                    except (ValueError,TypeError,KeyError,d.psycopg.Error):stats['image_metadata_review']+=1
                                event_ids.add(eid)
                                # Shared upsert can register a newly verified source venue.
                                # Report the stored decision, including its review flags.
                                facts=conn.execute('SELECT * FROM events WHERE id=%s',(eid,)).fetchone()
                                if duplicate:stats['duplicate_match']+=1
                                publisher_id=conn.execute('SELECT id FROM sources WHERE base_url=%s',(normalized['base_url'],)).fetchone()['id']
                                if not (args.expand_network and normalized['base_url'] in before_sources):conn.execute('''UPDATE sources SET enabled=true,source_category='dynamic_public_events',collection_method='automated_connector',
                                    last_attempted_refresh=now(),last_successful_refresh=now(),access_limitations=%s,metadata=metadata||%s::jsonb WHERE id=%s''',
                                    (permission['status'],d.Jsonb({'connector':'dynamic_structured','discovery_method':candidate['method'],'calendar_url':url}),publisher_id))
                                event={'id':eid,'name':row['name'],'date':row['date'],'source_url':row['source_url'],'category':row['category'],'outcome':result}
                                if facts['latitude'] is None:
                                    stats['location_review']+=1;review.append({**event,'reason':'unresolved_coordinates'})
                                else:
                                    miles=distance(args.lat,args.lon,facts['latitude'],facts['longitude']);event['distance_miles']=miles
                                    if miles<=args.radius and not facts['requires_review']:stats['within_radius']+=1;accepted.append(event)
                                    elif facts['requires_review']:review.append({**event,'reason':'temporal_review','flags':facts['review_reasons']})
                                    else:stats['outside_radius']+=1
                        except (ValueError,KeyError,TypeError,d.psycopg.Error) as exc:
                            stats['rejected']+=1;issues.append({'name':row.get('name'),'reason':str(exc).splitlines()[0]})
                    d.finish_run(conn,ingestion_id,Counter(processed=stats['event_candidates'],new=stats['new'],updated=stats['updated'],unchanged=stats['unchanged'],duplicates=stats['duplicate_match'],rejected=stats['rejected']),issues)
                if not (stats['new']+stats['updated']+stats['unchanged']):state='active' if current['state']=='active' else 'pending'
                if state=='pending' and re.search(r'403|429|access denial|Robots denied|Terms automation',d.dump(issues),re.I):state='disabled'
            except Budget as exc:
                deferred=True
                diagnostics['stopped']=str(exc);issues.append('Budget reached before source evaluation could finish: '+str(exc))
                state=current['state'];permission={'status':current['permission_status']}
            except (RuntimeError,ValueError,OSError) as exc:
                error=str(exc);issues.append(error)
                state='disabled' if re.search(r'403|429|Robots denied|Terms automation|Social/login',error,re.I) else 'failed'
                permission={'status':'restricted_or_unavailable','detail':error}
            with conn.transaction():
                from source_network import measure_yield
                measured=current['diagnostics'].get('yield') if args.registry_only or deferred else measure_yield(conn,event_ids,stats,issues,args.lat,args.lon,args.radius)
                sid=conn.execute('SELECT id FROM sources WHERE base_url=%s',('https://'+host,)).fetchone()
                conn.execute('''UPDATE discovery_candidates SET state=%s,source_id=%s,permission_status=%s,last_attempted_at=CASE WHEN %s THEN last_attempted_at ELSE now() END,
                    last_successful_at=CASE WHEN %s THEN now() ELSE last_successful_at END,
                    last_event_at=CASE WHEN %s THEN now() ELSE last_event_at END,diagnostics=%s WHERE canonical_url=%s''',
                    (state,sid['id'] if sid else None,permission['status'],deferred,state=='active' and not deferred,bool(stats['new']+stats['updated']+stats['unchanged']),
                     d.Jsonb({'stats':dict(stats),'issues':issues,'permission':permission,'pages':pages,'budget_deferred':deferred,
                        'yield':measured,'priority':candidate.get('priority')}),url))
                preserve_publisher=args.expand_network and 'https://'+host in before_sources
                if sid and not preserve_publisher:conn.execute('UPDATE sources SET collection_statistics=%s WHERE id=%s',(d.Jsonb(dict(stats)),sid['id']))
                if sid and state=='disabled' and not preserve_publisher:
                    conn.execute("UPDATE sources SET enabled=false WHERE id=%s AND metadata->>'connector'='dynamic_structured'",(sid['id'],))
            source_results.append({'url':url,'name':candidate.get('name'),'method':candidate['method'],'was_previously_active':current['state']=='active',
                'state':state,'permission':permission,'stats':dict(stats),'issues':issues,'pages':pages,'budget_deferred':deferred,
                'yield_before':current['diagnostics'].get('yield'),'yield':measured,'event_ids':sorted(event_ids)})
            counts.update(stats)
            if args.expand_network and not args.replay and not getattr(args,'deferred_only',False) and not getattr(args,'location_aware',False):
                # Only add one further shallow hop; retain the same total inspected-site budget.
                from source_network import diverse
                occupied={c['url'] for c in plan};hosts=Counter(domain(c['url']) for c in plan)
                branches=Counter(domain(c.get('evidence',{}).get('parent_url','')) for c in plan if c.get('depth',0)>1)
                denied={domain(r['canonical_url']) for r in conn.execute("SELECT canonical_url FROM discovery_candidates WHERE state IN ('disabled','failed')").fetchall()}
                known_hosts={domain(r['base_url']) for r in conn.execute('SELECT base_url FROM sources').fetchall()}
                frontier=client.frontier
                if getattr(args,'event_first',False):frontier=[c for c in frontier if c['method'].startswith('event_first_listing_')]
                for c in diverse(frontier):
                    if getattr(args,'event_first',False) and c.get('depth',0)>1:continue
                    if getattr(args,'event_first',False) and sum(c.get('depth',0)==1 for c in plan)>=15:break
                    if len(plan)>=args.max_candidates:break
                    h=domain(c['url'])
                    branch=domain(c.get('evidence',{}).get('parent_url',''))
                    if c.get('depth',0)>1 and branches[branch]>=3:continue
                    if c['url'] in occupied or h in denied or h in known_hosts or hosts[h]:continue
                    if conn.execute('SELECT 1 FROM discovery_candidates WHERE canonical_url=%s',(c['url'],)).fetchone():continue
                    if getattr(args,'event_first',False):c['calendar_window']=plan[0].get('calendar_window')
                    plan.append(c);occupied.add(c['url']);hosts[h]+=1;branches[branch]+=1;register_plan(conn,[c],None)
                client.frontier.clear();conn.commit()
            print(json.dumps({'candidate':counts['candidates_inspected'],'url':url,'state':state,'stats':dict(stats)},ensure_ascii=True),flush=True)
        for f,sha in original_hashes.items():assert hashlib.sha256((d.ROOT/f).read_bytes()).hexdigest()==sha
        report={'run_id':str(run_uuid),'checked_at':datetime.now(timezone.utc).isoformat(),'origin':{'name':'Selected geographic origin','latitude':args.lat,'longitude':args.lon,'radius_miles':args.radius},
            'limits':{'candidates':args.max_candidates,'network_requests':args.max_requests,'seconds':args.max_seconds,'calendar_link_depth':1,'calendar_links_per_site':2},
            'network_requests':len(client.log),'requests':client.log,'counts':dict(counts),'plan':plan,'osm_evidence':osm_meta,'attribution':ATTRIBUTION,
            'diagnostics':diagnostics,'sources':source_results,'accepted_nearby_events':accepted,'review_queue':review,
            'calendar_collection':getattr(client,'calendar_diagnostics',[]),
            'source_pages_attempted':len(getattr(client,'inspected_pages',[])),
            'categories':dict(Counter(e['category'] for e in accepted)),'original_input_hashes':original_hashes,
            'ai_used':False,'ai_note':'Deterministic metadata/feed parsing only. Messy pages without supported dates remain pending; no invented AI facts or model downloads.',
            'capabilities_not_proven':['General web-wide discovery','Undated ongoing experiences without explicit activity/availability evidence','Arbitrary HTML schedule extraction','Recurring ICS expansion']}
        report['network_expansion']={'enabled':args.expand_network,'new_registry_candidates':len({c['url'] for c in plan}-before_candidates),
            'newly_activated_sources':[r['base_url'] for r in conn.execute('SELECT base_url FROM sources WHERE enabled').fetchall() if r['base_url'] not in before_sources],
            'source_states':dict(Counter(s['state'] for s in source_results)), 'ai_issue':getattr(client,'ai_issue',None),
            'manual_research_sources_added':0}
        report['ai_attempted']=any(r.get('purpose')=='local_calendar_link_selection' for r in client.log)
        report['ai_used']=bool(getattr(client,'ai_link_calls',0))
        report['ai_selected_links']=getattr(client,'ai_selected_links',0)
        report['ai_cached_selections']=getattr(client,'ai_cached_selections',0)
        if report['ai_used']:report['ai_note']='Local Ollama selected only from supplied public links; event facts still come from deterministic source extraction.'
        d.write(d.ROOT/args.output,report)
        print(json.dumps({'output':args.output,'counts':dict(counts),'network_requests':len(client.log),'diagnostics':diagnostics},indent=2))
        return report


def arguments(argv=None):
    cfg=d.config();a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--lat',type=float,default=float(cfg.get('EVENT_ORIGIN_LAT',40.76729)))
    a.add_argument('--lon',type=float,default=float(cfg.get('EVENT_ORIGIN_LON',-74.597766)))
    a.add_argument('--radius',type=float,default=float(cfg.get('EVENT_RADIUS_MILES',20)))
    a.add_argument('--max-candidates',type=int,default=40);a.add_argument('--max-requests',type=int,default=80)
    a.add_argument('--max-seconds',type=int,default=600,help='Finite source-inspection wall-clock budget')
    a.add_argument('--refresh-only',action='store_true');a.add_argument('--replay');a.add_argument('--output',default='output/dynamic-discovery.json')
    a.add_argument('--expand-network',action='store_true',help='V2: expand from verified publisher snapshots; defer known Overpass blocker')
    a.add_argument('--ai-calendars',action='store_true',help='Use existing local Ollama only for ambiguous calendar-link selection')
    a.add_argument('--registry-only',action='store_true',help='Discover candidates without activating publishers or ingesting events')
    a.add_argument('--osm-extract',help='Workspace-local NJ .osm.pbf; uses local geography plus existing event-first links, never Overpass')
    a.add_argument('--deferred-only',action='store_true',help='Rank and evaluate only existing unattempted pending sources; no new source expansion or OSM extraction')
    a.add_argument('--event-first',action='store_true',help='Up to three configured event hubs and fifteen event-linked organizers; no OSM or generic website expansion')
    a.add_argument('--location-aware',action='store_true',help='Use selected coordinates and matching local geography, or one bounded public geographic query')
    a.add_argument('--region-code',dest='region_codes',action='append',default=[],help='Verified geographic region code, e.g. ISO subdivision; selects configured local extract, never an event publisher')
    args=a.parse_args(argv)
    if not (args.location_aware or args.event_first or args.osm_extract or args.deferred_only or args.refresh_only or args.expand_network or args.replay):args.event_first=True
    if args.location_aware:
        if args.event_first or args.osm_extract or args.deferred_only or args.refresh_only:a.error('--location-aware selects geography through the dataset registry; do not combine acquisition modes')
        args.expand_network=True
    if args.event_first:
        if args.osm_extract or args.deferred_only or args.refresh_only:a.error('--event-first cannot combine other acquisition modes')
        args.expand_network=True;args.max_candidates=min(args.max_candidates,18);args.max_requests=min(args.max_requests,60)
        if args.output=='output/dynamic-discovery.json':args.output='output/event-first-discovery.json'
    if args.deferred_only:
        if args.osm_extract or args.refresh_only:a.error('--deferred-only cannot extract geography or refresh already-active sources')
        args.expand_network=True
        if args.output=='output/dynamic-discovery.json':args.output='output/deferred-discovery.json'
    if args.osm_extract:
        if args.refresh_only:a.error('--osm-extract expands new sources; use --refresh-only separately for active sources')
        args.expand_network=True
    if args.expand_network and args.output=='output/dynamic-discovery.json':args.output='output/dynamic-discovery-v2.json'
    if not -90<=args.lat<=90 or not -180<=args.lon<=180 or not math.isfinite(args.radius) or args.radius<=0:a.error('Invalid origin/radius')
    if not 1<=args.max_candidates<=40 or not 1<=args.max_requests<=80:a.error('First implementation limits: 40 candidates and 80 requests maximum per cycle')
    if not 30<=args.max_seconds<=1800:a.error('Time budget must be between 30 and 1800 seconds')
    return args


if __name__=='__main__':
    from refresh_all import single_run
    with single_run():execute(arguments())
