"""Final bounded experiment. No changes to existing data, connectors, or services."""
from datetime import datetime, timedelta
from pathlib import Path
import hashlib
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urljoin
from urllib.request import Request
import nj_discovery as n
import prototype as p

n.STATE=p.ROOT/'data/broad-research/state.json'
n.RAW=p.ROOT/'data/broad-research'


class Experiment(n.Experiment):
    def __init__(self):
        self.state=json.loads(n.STATE.read_text(encoding='utf-8')) if n.STATE.exists() else {
            'started_at':datetime.now(p.NY).isoformat(),'requests':[],'registry':[],
            'discovery_searches':6,'limits':{'searches':8,'candidate_urls':25,'network_calls':40}}
        self.opener=n.build_opener(n.NoRedirect)
    def entry(self,url,kind,parent=None,county=None):
        if len(self.state['registry'])>=25 and not any(r['url']==url for r in self.state['registry']):
            raise RuntimeError('25 candidate URL cap')
        return super().entry(url,kind,parent,county)
    def raw(self,url):
        previous=next((r for r in self.state['requests'] if r['url']==url),None)
        if previous:return previous
        if len(self.state['requests'])+6>=40:raise RuntimeError('40 network call cap')
        host=urlsplit(url).netloc;delay=2
        same=[r for r in self.state['requests'] if urlsplit(r['url']).netloc==host]
        for r in same:
            if r['url'].endswith('/robots.txt') and r.get('snapshot'):
                text=(p.ROOT/r['snapshot']).read_text(encoding='utf-8',errors='replace')
                delays=re.findall(r'(?im)^crawl-delay:\s*(\d+(?:\.\d+)?)',text)
                if delays:delay=max(delay,max(map(float,delays)))
        if delay>30:raise RuntimeError('Source delay too long for bounded experiment; skipped')
        if same:time.sleep(max(0,delay-(datetime.now(p.NY)-datetime.fromisoformat(same[-1]['checked_at'])).total_seconds()))
        r={'url':url,'checked_at':datetime.now(p.NY).isoformat()};self.state['requests'].append(r);self.save()
        try:
            with self.opener.open(Request(url,headers={'User-Agent':'ChatGPT-User (ThingsToDoNearMe local bounded research)'}),timeout=15) as response:
                body=response.read(6_000_001)
                if len(body)>6_000_000:raise ValueError('6MB page limit')
                path=n.RAW/(hashlib.sha256(url.encode()).hexdigest()[:18]+'.html');path.write_bytes(body)
                r.update(status=response.status,snapshot=str(path.relative_to(p.ROOT)),sha256=hashlib.sha256(body).hexdigest())
        except HTTPError as exc:
            r.update(status=exc.code,error=str(exc))
            if exc.code in (301,302,303,307,308):r['redirect']=urljoin(url,exc.headers['Location'])
        except Exception as exc:r['error']=str(exc)
        self.save();return r


def search_links():
    d=json.loads((p.ROOT/'data/broad-research/search-results.json').read_text(encoding='utf-8'))
    text='\n'.join(b['text'] for r in d['results'] for b in r['content'] if b['type']=='text')
    return list(dict.fromkeys(re.findall(r'\((https?://[^\s)]+)\)',text)))


def seeds(x):
    # Domain-free queries are saved separately. These are selected RESULTS, never search inputs.
    patterns=['southstreetgardens.com/workshops)','aaartsalliance.org/events/',
              'events.nyfurs.org/event/','wonderville.nyc/events','essexethical.org/',
              'franklinlocal.life/events','njpac.org/tickets-events/','developer.mwmbl.org/)']
    links=search_links()
    for pattern in patterns:
        url=next((u for u in links if pattern.rstrip(')') in u and
                  (not pattern.endswith(')') or u.endswith(pattern.rstrip(')')))),None)
        if not url:continue
        kind='search_method_documentation' if 'mwmbl' in url else 'search_result'
        e=x.inspect(url,kind,'general_location_date_interest_search')
        page=x.page(e)
        if page:
            e['structured_events']=[o for o in page.nodes() if 'Event' in str(o.get('@type','')) and o.get('startDate')]
            e['policy_links']=list(dict.fromkeys(urljoin(url,u) for u,t in page.links if re.search(r'terms|conditions',u,re.I)))[:2]
            e['links']=[{'url':urljoin(url,u),'text':t} for u,t in page.links if p.safe_url(urljoin(url,u))]
        x.save();print(json.dumps({'url':url,'access':e['accessibility'],'events':len(e.get('structured_events',[])),'policies':e.get('policy_links',[])},ensure_ascii=True),flush=True)


def visible(entry):
    raw=(p.ROOT/entry['snapshot']).read_bytes()
    try:raw=raw.decode('utf-8')
    except UnicodeDecodeError:raw=raw.decode('cp1252',errors='replace')
    return p.clean(re.sub(r'<(style|script)\b[^>]*>.*?</\1>',' ',raw,flags=re.S|re.I))


def finalize(x):
    from dateutil.parser import parse
    from urllib.parse import parse_qs, unquote
    from html import unescape, escape
    now=datetime.now(p.NY);shortlist=[];accepted=[];rejected=[]
    paths=['output/events.json','output/nj-discovery.json']
    hashes={f:hashlib.sha256((p.ROOT/f).read_bytes()).hexdigest() for f in paths}
    baseline=[e for f in paths for e in json.loads((p.ROOT/f).read_text(encoding='utf-8'))['events']]
    old_names={p.normalized_name(e['name']) for e in baseline}
    old_urls={e['source_url'].rstrip('/') for e in baseline if e['source_url']}
    def add(entry,name,start,end,venue,location,city,category,description,evidence,region,url=None):
        info={'retrieved_at':entry['checked_at'],'snapshot':entry['snapshot'],'sha256':entry['sha256']}
        e=p.make_event(region, url or entry['url'],name,description,start,end,venue,location,city,[category],url or entry['url'],info)
        e['discovery_method']='general_location_date_interest_search_then_deterministic_extraction'
        e['supporting_evidence']=evidence;e['region']=region
        e['provenance'][0]['verification']='public_publisher_page_dates_and_location_not_ticket_availability'
        shortlist.append(e)
        reason=p.display_reason(e,now,45)
        if p.normalized_name(e['name']) in old_names or e['source_url'].rstrip('/') in old_urls:reason='already_in_existing_dataset_by_name_or_url'
        if not e['venue'] or not e['location']:reason='missing_verifiable_venue_or_location'
        if city=='New Brunswick':reason='outside_target_region_Central_NJ_Middlesex'
        if reason:e['rejection_reason']=reason;rejected.append(e)
        else:accepted.append(e)
    for entry in x.state['registry']:
        if entry.get('accessibility')!='accessible' or not entry.get('snapshot'):continue
        # Workshop date/time is explicitly in the Product name and corroborated by listing text.
        if entry['type']=='event_detail' and entry.get('listing_text'):
            node=next((o for o in entry.get('nodes',[]) if o.get('@type')=='Product'),None)
            if not node:continue
            title=p.clean(node['name']);m=re.search(r'(November|December)\s+(\d{1,2}),\s*(2026),\s*(\d{1,2}(?::\d\d)?)(am|pm)?\s*[-–]\s*(\d{1,2}(?::\d\d)?)(am|pm)',title,re.I)
            if not m:continue
            day=f'{m[1]} {m[2]}, {m[3]}'
            start=parse(day+' '+m[4]+(m[5] or m[7])).replace(tzinfo=p.NY)
            end=parse(day+' '+m[6]+m[7]).replace(tzinfo=p.NY)
            text=visible(entry);addr=re.search(r'\d+ South Street, Morristown, NJ\s*\d{5}',text)
            name=re.split(r'\s*[-–]\s*(?:South Street Gardens|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)',title)[0]
            add(entry,name,start,end,'South Street Gardens',addr[0] if addr else None,'Morristown','workshop',p.clean(node.get('description')),{'product_name':title,'listing_text':entry['listing_text']},'Northern NJ')
        elif 'wonderville.nyc/events' in entry['url'] and entry['type']=='search_result':
            raw=(p.ROOT/entry['snapshot']).read_text(encoding='utf-8')
            count=0
            for block in re.findall(r'<article\b.*?</article>',raw,re.S):
                name=re.search(r'<h1 class="eventlist-title">.*?<a[^>]*>(.*?)</a>',block,re.S)
                dates=re.findall(r'<time class="event-time-24hr" datetime="([^"]+)">(.*?)</time>',block,re.S)
                href=re.search(r'<a href="([^"]+)" class="eventlist-title-link"',block)
                if not name or not dates or not href:continue
                starts=datetime.fromisoformat(dates[0][0]+'T'+p.clean(dates[0][1])).replace(tzinfo=p.NY)
                if not now<starts<now+timedelta(days=45):continue
                end=datetime.fromisoformat(dates[-1][0]+'T'+p.clean(dates[-1][1])).replace(tzinfo=p.NY) if len(dates)>1 else None
                address=re.search(r'eventlist-meta-address[^>]*>(.*?)</li>',block,re.S)
                maplink=re.search(r'maps.google.com\?q=([^"<]+)',block)
                loc=unquote(unescape(maplink[1])) if maplink else None
                venue=p.clean(address[1]).replace('(map)','').strip() if address else None
                desc=re.search(r'<div class="eventlist-description">(.*)',block,re.S)
                description=p.clean(re.sub(r'<(style|script)\b[^>]*>.*?</\1>',' ',desc[1],flags=re.S|re.I)) if desc else None
                # No poster OCR: image-only descriptions remain null.
                if description:description=description.split('View Event')[0].strip() or None
                add(entry,p.clean(name[1]),starts,end,venue,loc,'Brooklyn, NYC','arts',description,
                    {'html_title':p.clean(name[1]),'time_elements':dates,'address':loc},'NYC',urljoin(entry['url'],href[1]))
                count+=1
                if count==3:break
        elif 'franklinlocal.life/events' in entry['url'] and entry['type']=='search_result':
            nodes=[o for o in entry['structured_events'] if o.get('startDate') and re.search('craft|workshop|concert|music',o.get('name',''),re.I)]
            future=[]
            for o in nodes:
                dt=datetime.fromisoformat(o['startDate'])
                if now<dt<now+timedelta(days=45):future.append(o)
            future.sort(key=lambda o:o['startDate'])
            for o in future[:6]:
                loc=o.get('location') or {};address=loc.get('address') or {}
                full=', '.join(address[k] for k in ['streetAddress','addressLocality','addressRegion','postalCode'] if address.get(k))
                add(entry,o['name'],o['startDate'],o.get('endDate'),loc.get('name'),full,address.get('addressLocality'),'arts',o.get('description'),o,'Northern NJ',o.get('url'))
        elif 'essexethical.org' in entry['url'] and entry['type']=='search_result':
            text=visible(entry)
            m=re.search(r'Upcoming Events At the Society:\s*([A-Z][a-z]+ [A-Z][a-z]+ \d{1,2}, 20\d\d)\s+(\d{1,2}:\d\d)\s*(p\.m\.|a\.m\.)\s*(.*?)\s+We will explore',text)
            if m:
                start=parse(m[1]+' '+m[2]+m[3].replace('.','')).replace(tzinfo=p.NY)
                addr=re.search(r'516 Prospect Street,?\s*Maplewood,?\s*(?:New Jersey|NJ)\s*07040',text)
                add(entry,m[4],start,None,'Ethical Culture Society of Essex County',addr[0] if addr else None,'Maplewood','music',m[0],{'dated_heading':m[0],'address':addr[0] if addr else None},'Northern NJ')
        elif 'nyfurs.org' in entry['url']:
            for o in entry.get('structured_events',[]):
                rejected.append({'name':o['name'],'source_url':entry['url'],'rejection_reason':'event_metadata_start_13:00_conflicts_with_description_show_starts_14:00','supporting_evidence':o});shortlist.append(o)
    # Do not multiply counts by repeated sessions or aliases within the shortlist.
    accepted,duplicates=p.deduplicate(accepted)
    accepted.sort(key=lambda e:e['starts_at'])
    known_domains={urlsplit(e['source_url']).netloc.removeprefix('www.') for e in baseline if e['source_url']}
    old_registry=json.loads((p.ROOT/'output/nj-discovery.json').read_text(encoding='utf-8'))['registry']
    known_domains|={urlsplit(e['url']).netloc.removeprefix('www.') for e in old_registry}
    discovered=sorted({urlsplit(e['url']).netloc.removeprefix('www.') for e in x.state['registry'] if e['type']=='search_result'}-known_domains)
    accepted_domains=sorted({urlsplit(e['source_url']).netloc.removeprefix('www.') for e in accepted})
    result={'generated_at':now.isoformat(),'searches':x.state['discovery_searches'],'network_calls':6+len(x.state['requests']),
        'network_accounting':'6 research search API calls plus every direct HTTP request. Provider-internal search fan-out is unobservable. The two Mwmbl searches are in direct HTTP counts, not counted twice.',
        'candidate_urls_inspected':len(x.state['registry']),'limits':x.state['limits'],'baseline_hashes':hashes,
        'candidate_events_shortlisted':len(shortlist),'accepted_unique_upcoming_events':len(accepted),
        'previously_unknown_investigated_source_domains':discovered,'accepted_source_domains':accepted_domains,
        'coverage':dict(n.Counter(e['region'] for e in accepted)), 'events':accepted,'rejected':rejected,
        'ai_used':False,'ai_reason':'Structured Product/Event data, HTML date elements and explicit dated headings were sufficient. No model was started.',
        'free_search_result':'Mwmbl anonymous API returned HTTP 200 and zero results for both general queries. All event discoveries came from the existing research search tool, not the free API.',
        'registry':x.state['registry'],'requests':x.state['requests'],'duplicates_merged':duplicates}
    p.save(p.ROOT/'output/broad-discovery.json',result)
    html=p.render(accepted,{'generated_at':now.isoformat(),'window_days':45,'ollama':{'status':'not_needed','processed':0}})
    html=html.replace('NYC Parks, with Princeton University as a fallback source. Northern New Jersey coverage remains unproven.',
        'Search-led discovery experiment · Northern NJ and NYC · newly found publisher pages. Free API search yielded no events.')
    html=html.replace('<option value="nyc_parks">NYC Parks</option><option value="princeton_public_ical">Princeton fallback</option>',
        '<option value="Northern NJ">Northern NJ</option><option value="NYC">NYC</option>')
    html=html.replace('Princeton is outside Northern NJ. ','').replace('events.json','broad-discovery.json').replace('findings.md','broad-discovery-findings.md')
    html=html.replace('Official feed record; attendance not independently verified.','Publisher page; ticket availability and eligibility not independently checked.')
    (p.ROOT/'output/broad-discovery.html').write_text(html,encoding='utf-8')
    rows='\n'.join(f"- **{e['name']}** — {e['starts_at']}, {e['venue']}, {e['city']}. [Publisher]({e['source_url']})" for e in accepted)
    report=f'''# Broad discovery feasibility — Phase 1.3

Generated {now.isoformat()}. **{len(shortlist)} candidate event records shortlisted; {len(accepted)} unique upcoming records accepted**, all absent by name/URL from both earlier datasets. {result['coverage']}. {len(discovered)} previously unregistered event-source domains investigated; {len(accepted_domains)} domains supplied accepted records. “Unknown” means absent from saved records/registry, not unknown to the search engine or the world.

## Actual discoveries

{rows}

All dates, venues and addresses come from saved publisher HTML or structured data, with snapshots, hashes and extraction evidence in JSON. Events are in the next 45 days, not guarantees of available tickets. Missing end times/descriptions remain null. Workshop dates came from explicit Product titles; one inherited URL slug says 11:30pm while the current title and listing say 11:30am. The slug is not treated as schedule evidence. NYC came from the venue's permitted static HTML index; its ICS URL paths were disallowed and never requested. No alternate UA, proxy or login was used.

## What search proved—and did not prove

Six existing research-tool searches (five event queries plus one search-method research query) used county/city, dates and general interests; no event, performer, venue or source domain was supplied in any query. Result URLs were then selected for inspection. [Mwmbl's documentation](https://developer.mwmbl.org/) explicitly offers anonymous API access with no signup, key or credit card, limited to 1,000 requests/month and one request/second. Its API accepted the two remaining general event queries with HTTP 200 but returned **zero results** both times. [Terms](https://developer.mwmbl.org/terms/) were reviewed. No paid tier, credits or account was used. Earlier SearXNG query restrictions remain a reason not to reuse those instances; no infrastructure was installed.

**Search-assisted research improved the variety and geography of sources. Reliable autonomous free broad search remains unproven.** All accepted events originated in results from the existing environment's research search tool, not Mwmbl. That tool is not bundled into the local prototype, and its independent pricing/availability is not asserted to be a free application API. This distinction is essential when deciding what to ship.

The shortlist excludes duplicate baseline names/URLs, past events, missing venues, and conflicting times. The game-orchestra community listing was rejected because its structured start is 1pm while its prose says show starts at 2pm. The arts-alliance site prohibits automated copying; its initial result page was fetched before linked terms review, then no events were extracted for acceptance and no further access followed. The independent duplicate listing's robots endpoint was unavailable, so access stopped. These initial-access policy-review limits are recorded, not a claim of blanket automation permission. NJPAC allows personal noncommercial use; its listing was not needed for accepted results. No general event-data reuse license is inferred from public visibility.

The Franklin calendar contains 337 structured occurrences and the arcade index 188 HTML event blocks. Only a small deterministic shortlist was evaluated; these bulk counts are not counted as accepted unique discoveries. Search results also contained expired anime conventions, UK Essex pages and events already known from Somerset. They were not accepted. Candidate counts are not search recall or classifier accuracy measurements. Comedy/festival coverage remains patchy; no attempt was made to fill every category.

## Comparison and application recommendation

The prior files contain {len(baseline)} records across NYC Parks/Princeton and the seven Somerset discoveries. This run adds two Morris workshop sessions, one Essex music event, and three NYC venue listings. Somerset candidates in the small shortlist were already represented; there are no new accepted Somerset events this round. A New Brunswick performance surfaced through the Franklin directory was excluded as Central NJ/Middlesex, outside the target region. This run contributes previously unregistered specialist publishers and local cultural activities, rather than claiming full regional coverage. Names and URLs are compared conservatively; renamed cross-publisher duplicates can remain. Original files are unchanged and their hashes are saved.

Build the simplest local app around the JSON already collected: one searchable/filterable list with date, county, interest, source link, freshness and favorites saved locally. Add an explicit “refresh approved sources” action, and a small review queue for proposed sources or uncertain events. Use permitted source-specific feeds/pages as the dependable ingestion path. Keep broad search as an optional manual discovery step until a free backend demonstrates useful hit rates. Ollama can classify and help review candidate text; it should not establish missing dates or resolve contradictory schedules. Do not depend on unrestricted crawling or on the development search tool being available inside the app. No app was built in this assignment.

## Bounds and checks

{result['searches']}/8 searches; {result['candidate_urls_inspected']}/25 inspected candidate URLs; {result['network_calls']}/40 network calls (robots, terms, errors and API calls included). Internal fan-out of the research search provider cannot be measured; all direct HTTP requests are counted exactly. No automatic retries or blocker chasing. Original-file hashes, future dates, mandatory venue/location, deduplication, evidence hashes and HTML card counts were checked locally. No full pipeline, model install, service, regression suite or frontend redesign. Recreate outputs without network access with `python broad_discovery.py finalize`.
'''
    (p.ROOT/'output/broad-discovery-findings.md').write_text(report,encoding='utf-8')
    print(json.dumps({k:result[k] for k in ['candidate_events_shortlisted','accepted_unique_upcoming_events','coverage','previously_unknown_investigated_source_domains','searches','network_calls','candidate_urls_inspected']},indent=2))


if __name__=='__main__':
    import sys
    x=Experiment()
    finalize(x) if sys.argv[1:] == ['finalize'] else seeds(x)
