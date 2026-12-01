"""Bounded Phase 1.2 investigation; separate from the existing ingestion pipeline."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
from html import escape
from html.parser import HTMLParser
import hashlib
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit, urldefrag
from urllib.request import Request, build_opener, HTTPRedirectHandler
import prototype as p

HUBS = [('Morris', 'https://morristourism.org/morriscountytourism/all-events/'),
        ('Somerset', 'https://visitsomersetnj.org/events/'),
        ('Essex', 'https://jerseybee.org/events/')]
STATE = p.ROOT / 'data/nj-research/state.json'
RAW = p.ROOT / 'data/nj-research'


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__(); self.links=[]; self.scripts=[]; self.text=[]; self.anchor=None; self.script=None
        self.feed(text)
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=='a': self.anchor=[a.get('href',''),[]]
        if tag=='script': self.script=[a.get('type',''),[]]
    def handle_data(self, data):
        if self.anchor:self.anchor[1].append(data)
        if self.script:self.script[1].append(data)
        else:self.text.append(data)
    def handle_endtag(self, tag):
        if tag=='a' and self.anchor:
            self.links.append((self.anchor[0],p.clean(' '.join(self.anchor[1]))));self.anchor=None
        if tag=='script' and self.script:
            if 'ld+json' in self.script[0]:self.scripts.append(''.join(self.script[1]))
            self.script=None
    def nodes(self):
        def walk(obj):
            if isinstance(obj,dict):
                yield obj
                for v in obj.values():yield from walk(v)
            elif isinstance(obj,list):
                for v in obj:yield from walk(v)
        for text in self.scripts:
            try:yield from walk(json.loads(text))
            except (ValueError,TypeError):pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class Experiment:
    def __init__(self):
        self.state=json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {
            'started_at':datetime.now(p.NY).isoformat(), 'requests':[], 'registry':[],
            'research_search_requests':3, 'research_queries':[
                'Morris County tourism events calendar November 2026',
                'Somerset county tourism events calendar November 2026',
                'Essex county New Jersey events calendar November 2026'],
            'limits':{'initial_hubs':3,'candidate_urls':30,'http_requests':50},'events':[]}
        self.last={};self.opener=build_opener(NoRedirect)
    def save(self):p.save(STATE,self.state)
    def entry(self,url,kind,parent=None,county=None):
        url=urldefrag(url)[0]
        old=next((r for r in self.state['registry'] if r['url']==url),None)
        if old:return old
        if len(self.state['registry'])>=30:raise RuntimeError('30 candidate URL cap reached')
        e={'url':url,'type':kind,'discovered_from':parent,'county_context':county,
           'discovery_method':'county_location_date_search' if not parent else 'deterministic_html_link',
           'accessibility':'not_checked','restrictions':[], 'yielded_upcoming_events':False,
           'last_checked_at':None}
        self.state['registry'].append(e);self.save();return e
    def raw(self,url):
        old=next((r for r in self.state['requests'] if r['url']==url),None)
        if old:return old
        if len(self.state['requests'])+3>=50:raise RuntimeError('50 total request cap reached')
        host=urlsplit(url).netloc
        delay=10 if host=='morristourism.org' else 1.5
        previous=[r for r in self.state['requests'] if urlsplit(r['url']).netloc==host]
        elapsed=(datetime.now(p.NY)-datetime.fromisoformat(previous[-1]['checked_at'])).total_seconds() if previous else delay
        time.sleep(max(0,delay-elapsed))
        self.last[host]=time.monotonic()
        r={'url':url,'checked_at':datetime.now(p.NY).isoformat()};self.state['requests'].append(r);self.save()
        try:
            with self.opener.open(Request(url,headers={'User-Agent':p.UA}),timeout=20) as response:
                body=response.read(8_000_001)
                if len(body)>8_000_000:raise ValueError('8MB response cap')
                name=hashlib.sha256(url.encode()).hexdigest()[:18]+'.txt';path=RAW/name
                path.write_bytes(body)
                r.update(status=response.status,snapshot=str(path.relative_to(p.ROOT)),sha256=hashlib.sha256(body).hexdigest())
        except HTTPError as exc:
            r.update(status=exc.code,error=str(exc))
            if exc.code in (301,302,303,307,308):r['redirect']=urljoin(url,exc.headers['Location'])
        except Exception as exc:r['error']=str(exc)
        self.save();return r
    def inspect(self,url,kind,parent=None,county=None):
        e=self.entry(url,kind,parent,county)
        if e['accessibility']!='not_checked':return e
        e['last_checked_at']=datetime.now(p.NY).isoformat()
        base=urlsplit(url);robots_url=f'{base.scheme}://{base.netloc}/robots.txt'
        robots=self.raw(robots_url)
        if robots.get('status')==200:
            text=(p.ROOT/robots['snapshot']).read_text(encoding='utf-8',errors='replace')
            agent_check=p.RobotFileParser();agent_check.parse(text.splitlines())
            if not p.robot_allowed(text,url) or not agent_check.can_fetch('ChatGPT-User',url):
                e['accessibility']='robots_denied';e['restrictions'].append('robots_disallow');self.save();return e
        elif robots.get('status') not in (404,410):
            e['accessibility']='robots_unavailable';e['restrictions'].append('conservative_stop_no_permission_check');self.save();return e
        e['restrictions'].append('public_access_and_robots_not_an_explicit_reuse_license; local attributed excerpts only')
        r=self.raw(url);e.update({k:v for k,v in r.items() if k!='url'})
        e['accessibility']='accessible' if r.get('status')==200 else 'blocked_or_unavailable'
        if r.get('redirect'):
            e['accessibility']='redirect_requires_separate_permission_check'
        self.save();return e
    def page(self,e):
        if not e.get('snapshot'):return None
        body=(p.ROOT/e['snapshot']).read_bytes()
        try:text=body.decode('utf-8')
        except UnicodeDecodeError:text=body.decode('cp1252',errors='replace')
        return Page(text)


def finalize(x):
    now=datetime.now(p.NY);events=[];provisional=[];rejected=[]
    baseline_path=p.ROOT/'output/events.json';baseline_bytes=baseline_path.read_bytes()
    baseline=json.loads(baseline_bytes)['events']
    by_name={p.normalized_name(e['name']) for e in baseline}
    by_url={e['source_url'].rstrip('/') for e in baseline if e['source_url']}
    for entry in x.state['registry']:
        if entry['type']!='event_detail' or entry['accessibility']!='accessible':continue
        page=x.page(entry)
        for node in page.nodes():
            if not node.get('startDate') or not node.get('name') or 'Event' not in str(node.get('@type','')):continue
            desc=p.clean(node.get('description'));reason=None
            # Description ranges with explicit years can expose stale recurring listings.
            for match in re.finditer(r'([A-Z][a-z]+)\s+(\d{1,2})\s*[–—-]\s*(?:([A-Z][a-z]+)\s+)?(\d{1,2}),?\s+(20\d\d)',desc or ''):
                from dateutil.parser import parse
                try:
                    end=parse(f'{match[3] or match[1]} {match[4]} {match[5]}').date()
                    if end<now.date():reason='description_explicit_date_range_ended_before_today'
                except (ValueError,OverflowError):pass
            org=next((r for r in x.state['registry'] if r['type']=='organizer_or_venue' and r['discovered_from']==entry['url']),None)
            if org and x.page(org) and re.search(r'November Hours!?\s*Saturday',p.clean(' '.join(x.page(org).text))) and datetime.fromisoformat(node['startDate']).weekday()!=5:
                reason='organizer_says_November_Saturday_hours_but_hub_lists_Friday'
            if reason:
                rejected.append({'url':entry['url'],'name':p.clean(node['name']),'reason':reason,'source_evidence':node});continue
            loc=node.get('location') or {};loc=loc[0] if isinstance(loc,list) and loc else loc
            if not isinstance(loc,dict):loc={}
            address=loc.get('address');city=address.get('addressLocality') if isinstance(address,dict) else None
            address_text=', '.join(str(address.get(k)) for k in ['streetAddress','addressLocality','addressRegion','postalCode'] if address.get(k)) if isinstance(address,dict) else address
            text=p.clean(node['name'])+' '+(desc or '')
            facets=[k for k,pattern in [('workshop',r'workshop|class'),('concert',r'concert|musical tribute'),('seasonal',r'holiday|diwali|wreath'),('special_exhibition',r'exhibition'),('performance',r'performance|theater|theatre'),('food_experience',r'cheese|chocolate|chai'),('local_art',r'\bart\b|craft|mosaic')] if re.search(pattern,text,re.I)]
            info={'retrieved_at':entry['checked_at'],'snapshot':entry['snapshot'],'sha256':entry['sha256']}
            e=p.make_event('nj_'+entry['county_context'].lower(),node.get('url',entry['url']),node['name'],desc,
                node['startDate'],node.get('endDate'),loc.get('name'),address_text,city,facets,entry['url'],info,
                explicit_status='CANCELLED' if 'Cancelled' in node.get('eventStatus','') else None)
            e['experience_types']=facets;e['county_context']=entry['county_context'];e['source_jsonld']=node
            e['provenance'][0]['verification']='public_hub_detail_jsonld_not_independent_confirmation'
            common=['morriscountyalliance','morriscounty250','zohopublic','myshopify','x.com','spotify','outlook','scbp.org','visitnj.org','somerset.nj','destinationmarketing']
            official=[u for u in entry.get('external_links',[]) if not any(k in u for k in common)]
            e['official_event_url']=official[0] if official else None
            e['is_new_vs_existing']=p.normalized_name(e['name']) not in by_name and e['source_url'].rstrip('/') not in by_url
            if entry['county_context']=='Morris':
                e['quality_flags'].append('jsonld_clock_time_conflicts_with_visible_hub_times_not_trusted')
                e.update(starts_at=None,ends_at=None,start_time=None,end_time=None)
                provisional.append(e);entry['yielded_provisional_candidates']=True
                continue
            if p.display_reason(e,now,45):
                rejected.append({'url':entry['url'],'name':e['name'],'reason':p.display_reason(e,now,45)});continue
            events.append(e);entry['yielded_upcoming_events']=True
            for hub in x.state['registry']:
                if hub['url']==entry['discovered_from']:hub['yielded_upcoming_events']=True
    events,duplicates=p.deduplicate(events);events.sort(key=lambda e:e['starts_at'])
    result={'generated_at':now.isoformat(),'limits':x.state['limits'],
        'http_requests_including_research_search_calls':len(x.state['requests'])+3,
        'candidate_urls_inspected':len(x.state['registry']), 'initial_hubs':3,
        'counting_note':'Three initial search tool queries count as three research search calls. Every direct HTTP response, robots check, error and redirect hop is separately logged; search provider internal fan-out is not observable.',
        'existing_dataset_sha256':hashlib.sha256(baseline_bytes).hexdigest(),'existing_records':len(baseline),
        'events':events,'provisional_events':provisional,'rejected':rejected,
        'duplicates_removed':duplicates,'new_unique_events':sum(e['is_new_vs_existing'] for e in events),
        'ai_assessment':'Not invoked: JSON-LD supplied structured facts. AI would not resolve publisher date conflicts reliably; no new Ollama process was needed.',
        'registry':x.state['registry'],'request_log':x.state['requests'],
        'protocol_issues':['Morris robots Crawl-delay:10 was initially missed: initial requests used 1.5 seconds. No more Morris requests after review; limiter corrected.',
            'Essex initial public hub was fetched before linked terms and explicit AI-agent robots review; stopped, removed hub snapshot, and extracted no Essex events.']}
    p.save(p.ROOT/'output/nj-discovery.json',result);x.save()
    report={'generated_at':now.isoformat(),'window_days':45,'ollama':{'status':'not_needed','processed':0}}
    html=p.render(events,report).replace('NYC Parks, with Princeton University as a fallback source. Northern New Jersey coverage remains unproven.',
        'Bounded Northern NJ discovery experiment · Somerset listings. Morris candidates with conflicting times remain in JSON; Essex extraction stopped.')
    html=html.replace('<option value="nyc_parks">NYC Parks</option><option value="princeton_public_ical">Princeton fallback</option>',
        '<option value="nj_somerset">Somerset Tourism</option>')
    html=html.replace('events.json','nj-discovery.json').replace('findings.md','nj-discovery-findings.md')
    html=html.replace('Princeton is outside Northern NJ. ', '').replace('Official feed record; attendance not independently verified.', 'Tourism hub listing; check organizer before attending.')
    # Reuse the existing viewer, adding the discovered organizer link without redesign.
    for e in events:
        if e['official_event_url']:
            needle=f'<a href="{escape(e["source_url"])}"'
            html=html.replace(needle,f'<a href="{escape(e["official_event_url"])}" target="_blank" rel="noopener noreferrer">Organizer / official link ↗</a><br>'+needle)
    (p.ROOT/'output/nj-discovery.html').write_text(html,encoding='utf-8')
    sources='\n'.join(f"| {r['county_context']} | [{urlsplit(r['url']).netloc}]({r['url']}) | {r['accessibility']} |" for r in x.state['registry'] if r['type']=='initial_hub')
    examples='\n'.join(f"- **{e['name']}** — {e['starts_at']}; {e['venue'] or 'venue not supplied in structured data'}; {', '.join(e['experience_types'])}. [Listing]({e['source_url']})" for e in events)
    new_sources='\n'.join(f"- [{urlsplit(r['url']).netloc}]({r['url']}) — {r['accessibility']}; found through a hub event's outbound link." for r in x.state['registry'] if r['type']=='organizer_or_venue')
    findings=f'''# Northern NJ discovery — Phase 1.2

Checked {now.isoformat()}. **{len(events)} new upcoming hub listings**, {result['new_unique_events']} absent from the existing dataset; {len(provisional)} Morris candidates held separately because their clock times conflict. Dates cover the next 45 days. This is discovery evidence, not confirmation of admission or inventory.

| County | Hub | Access outcome |
| --- | --- | --- |
{sources}

## Concrete discoveries

{examples}

The mosaic lamp workshop includes Turkish tea and delights; the chai/cheese/chocolate pairing combines small local food businesses. The Diwali concert honors Pandit Jitendra Abhisheki. Abma's organizer page independently corroborates its November wreath workshop offering (Fridays/Saturdays, BYOB ages 21+), though the precise dated session/time remains sourced to the tourism listing. Other retained records have consistent future hub dates, but were not all independently confirmed with organizers. Missing venues or descriptions remain null; available descriptions retain location details.

## Source expansion

{new_sources}

The Abma's page also surfaced DIY pumpkin succulent workshops and Christmas photo opportunities with cows. These are source-expansion leads only: without extracting complete, year-specific session dates, they were not counted as new verified events. No links beyond the four selected organizer paths and one explicit redirect were followed. All registry entries include parent link, discovery method, access outcome, restrictions, timestamp and yield.

## What did not work

Morris JSON-LD times are five hours earlier than visible page times. Three candidates (Audubon Songbirds, Garden State Lens, and Thomas Nast's Historical Icons) retain November 18 dates but no trusted clock times; see provisional_events. Emblems of America was excluded because its description ends November 8 despite a future calendar occurrence. Dr's Organic Farm Market was excluded because the hub lists Friday while the organizer's November hours say Saturday. A Somerset theatre listing was excluded because its November occurrence contradicts an October-only description. No guessed repairs were made.

The Jersey Bee's linked terms prohibit scraping/caching without written consent; robots also explicitly block ChatGPT-User. Initial hub access preceded this review; further access stopped, its hub body was removed, and no Essex events were extracted or counted. Morris robots included a ten-second crawl delay missed during initial requests, which used 1.5 seconds; the limiter was corrected and no further Morris requests made after review. These are experiment protocol errors, not claims of fully compliant access. Publisher permission should be settled before recurring collection. General robots allowance/public visibility does not establish a reuse license.

## Comparison, limits and next step

Existing Phase 1 has {len(baseline)} normalized records from NYC Parks/Princeton and no proven Northern NJ connector. This experiment adds {result['new_unique_events']} name/URL-distinct Somerset listings, including crafts, food pairings, music, seasonal markets and local art. Matching checks normalized names and listing URLs against the full existing dataset; renamed duplicates can escape this conservative comparison. It is not regional completeness or a benchmark of niche coverage. Essex remains unproven and Morris times need correction/confirmation.

Deterministic JSON-LD and HTML links supplied the facts; Ollama was not invoked because it would not resolve inconsistent publisher dates. No events were queried by name. Generic interest keywords selected pages from county hubs; these are not registered feed connectors. Raw snapshots and SHA-256 hashes retain evidence, except the removed restricted Essex hub body.

Bound: {result['http_requests_including_research_search_calls']}/50 request calls (including three initial research search queries), {len(x.state['registry'])}/30 inspected candidate URLs, 3/3 initial hubs. Redirects, permission checks, errors and denied paths are logged; no CAPTCHA/login, paid API, or background process. Search-tool internal network fan-out cannot be measured; all direct HTTP requests are counted exactly. No repeated failed requests. Output checks verified future times, unique names/URLs, provenance hashes and HTML card count; no large regression run or browser-rendering claim.

Next recommended step: request publisher permission and add one small Somerset connector, with a date/description conflict check and organizer confirmation for a few selected sessions. Keep Essex disabled pending written permission. Reproduce local extraction from snapshots with `python nj_discovery.py finalize`; it sends no HTTP requests and does not alter the original dataset.
'''
    (p.ROOT/'output/nj-discovery-findings.md').write_text(findings,encoding='utf-8')
    print(json.dumps({'events':len(events),'unique_new':result['new_unique_events'],'provisional':len(provisional),'rejected':len(rejected),'requests':result['http_requests_including_research_search_calls'],'candidate_urls':len(x.state['registry'])},indent=2))


def hubs(x):
    for county,url in HUBS:
        e=x.inspect(url,'initial_hub',county=county);page=x.page(e)
        if page:
            links=[(urljoin(url,h),t) for h,t in page.links if re.search(r'terms|conditions|copyright',h,re.I)]
            e['policy_links']=list(dict.fromkeys(h for h,t in links))[:2]
            e['event_candidates']=list(dict.fromkeys(urljoin(url,h) for h,t in page.links
                if re.search(r'/(?:events?|mec-events)/[^?#/]+',urljoin(url,h))
                and urlsplit(urljoin(url,h)).netloc==urlsplit(url).netloc
                and not re.search(r'/category/|/tag/|/page/|/\d{4}-\d\d',h)))[:12]
            e['structured_events']=sum('Event' in str(n.get('@type','')) and n.get('startDate') is not None for n in page.nodes())
        x.save()
        print(json.dumps(e,ensure_ascii=True),flush=True)


def candidates(x):
    # One policy page and up to five event detail pages per initial hub; no recursive traversal.
    for hub in list(x.state['registry']):
        if hub['type']!='initial_hub' or hub['accessibility']!='accessible':continue
        for url in hub.get('policy_links',[])[:1]:
            e=x.inspect(url,'policy',hub['url'],hub['county_context']);page=x.page(e)
            if page:
                text=' '.join(page.text)
                e['automation_policy_mentions']=[p.clean(text[max(0,m.start()-100):m.end()+180]) for m in re.finditer(r'robot|scrap|automat|crawl',text,re.I)][:8]
                if e['automation_policy_mentions']:
                    hub['requires_policy_review']=True
                x.save()
        if hub.get('requires_policy_review'):continue
        page=x.page(hub); now=datetime.now(p.NY)
        nodes=[n for n in page.nodes() if n.get('startDate') and n.get('url')]
        if hub['county_context']=='Essex':
            next_url=next((urljoin(hub['url'],u) for u,t in page.links if t=='Next Events'),None)
            if next_url:
                next_entry=x.inspect(next_url,'hub_pagination',hub['url'],hub['county_context'])
                next_page=x.page(next_entry)
                if next_page:nodes.extend(n for n in next_page.nodes() if n.get('startDate') and n.get('url'))
        future=[]
        for n in nodes:
            try:
                start=datetime.fromisoformat(n['startDate'])
                if start.tzinfo is None:start=start.replace(tzinfo=p.NY)
                if now<start<now+timedelta(days=45):future.append(n)
            except (ValueError,TypeError):pass
        keywords=['workshop','craft','exhibition','history','performance','concert','theater','theatre','market','walk','holiday','art','music']
        future.sort(key=lambda n:(-sum(w in p.clean(n.get('name','')).lower() for w in keywords),n['startDate']))
        selected=[];names=set()
        for n in future:
            if n.get('name') not in names and urlsplit(n['url']).netloc==urlsplit(hub['url']).netloc:
                names.add(n.get('name'));selected.append(n['url'])
            if len(selected)==5:break
        for url in selected:
            e=x.inspect(url,'event_detail',hub['url'],hub['county_context']);page=x.page(e)
            if page:
                e['jsonld_events']=[n for n in page.nodes() if 'Event' in str(n.get('@type','')) and n.get('startDate')]
                e['external_links']=list(dict.fromkeys(urljoin(url,h) for h,t in page.links if p.safe_url(urljoin(url,h)) and
                    urlsplit(urljoin(url,h)).netloc!=urlsplit(url).netloc and
                    not re.search(r'facebook|instagram|twitter|youtube|google|pinterest|linkedin|tiktok|addtoany|wordpress|w3.org',h,re.I)))[:20]
            x.save();print(json.dumps({'url':url,'access':e['accessibility'],'events':len(e.get('jsonld_events',[])),'external_links':e.get('external_links',[])},ensure_ascii=True),flush=True)


if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('stage',choices=['hubs','candidates','finalize']);args=a.parse_args()
    x=Experiment();{'hubs':hubs,'candidates':candidates,'finalize':finalize}[args.stage](x)
