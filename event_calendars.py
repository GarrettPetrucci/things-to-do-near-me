"""Advertised public The Events Calendar REST reader for shared discovery.

No guessed endpoints: a publisher HTML alternate link and the API's public GET
route descriptor must both advertise the capability before event collection.
"""
import copy
import calendar
import json
import re
from datetime import datetime,timedelta,timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs,urljoin,urlsplit,urlencode
from zoneinfo import ZoneInfo
import event_db as d
import prototype as p


def alternate_feeds(body,meta):
    """Only publisher-advertised feeds; no guessed endpoints."""
    class Links(HTMLParser):
        def __init__(self):super().__init__();self.links=[]
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=='link' and 'alternate' in a.get('rel','').lower().split() and a.get('type','').lower() in (
                'text/calendar','application/rss+xml','application/atom+xml'):
                self.links.append((urljoin(meta['url'],a.get('href','')),'calendar feed '+a['type']))
    page=Links();page.feed(body.decode('utf-8',errors='replace'));return page.links


def embedded_site_maps(text):
    """Read publisher map component data without running publisher JavaScript."""
    class Maps(HTMLParser):
        def __init__(self):
            super().__init__()
            self.entries=[]

        def handle_starttag(self,tag,attrs):
            context=dict(attrs).get('data-context')
            if not context or 'mapLat' not in context or 'mapLng' not in context:
                return
            try:
                location=json.loads(context).get('location')
            except (ValueError,AttributeError):
                return
            if isinstance(location,dict):
                self.entries.append(location)

    parser=Maps();parser.feed(text)
    return parser.entries


def exact_site_map(venue,address,maps):
    if not venue or not address:
        return None
    normalize=lambda value:re.sub(r'[^\w]+',' ',str(value).casefold()).strip()
    points={}
    for entry in maps:
        full=[entry.get(k) for k in ('addressLine1','addressLine2','addressCountry')]
        if not all(isinstance(value,str) and value.strip() for value in full) or normalize(venue)!=normalize(entry.get('addressTitle')):
            continue
        if normalize(address) not in (normalize(' '.join(full)),normalize(' '.join(full[:2]))):
            continue
        try:
            lat,lon=float(entry['mapLat']),float(entry['mapLng'])
        except (ValueError,TypeError,KeyError):
            continue
        if -90<=lat<=90 and -180<=lon<=180:
            points[(lat,lon)]=entry
    return next(iter(points.items())) if len(points)==1 else None


DATE_TAG=re.compile(r'\s*\|\s*([A-Z][a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\s*$',re.I)


def card_series(row,calendar_url):
    """Only group explicit date-suffixed programs with an identified recurring act."""
    label=DATE_TAG.search(row['name'])
    start=d.timestamp(row.get('starts_at'))
    if not label or not start or not row.get('venue') or not row.get('location'):
        return
    local=start.astimezone(ZoneInfo(row['timezone']))
    if label[1].casefold() not in (local.strftime('%B').casefold(),local.strftime('%b').casefold()) or int(label[2])!=local.day:
        return
    description=row.get('description') or ''
    act=(re.fullmatch(r'(?:Live Music(?: in the [^.!?]+?)? by)\s+([^.!?]+)[.!]?',description,re.I)
         or re.fullmatch(r'([^.!?]+) performs(?: in| at) [^.!?]+[.!]?',description,re.I))
    if not act:
        return
    title=row['name'][:label.start()].strip()
    # Source permalink and full date remain on each performance for provenance.
    identity=d.digest([title.casefold(),row['venue'].casefold(),row['location'].casefold(),act[1].strip().casefold()])[:24]
    row.update(name=title+' — '+act[1].strip(), source_event_id=calendar_url+'#published-act-'+identity,
               occurrence_key=row['starts_at'])
    if re.search(r'\blive music\b|\bjazz\b', title+' '+description, re.I):
        row.update(category='concert', source_categories=['concert'])


def scoped_archive_rule(url):
    """Opt in by reviewed calendar URL. Arbitrary publisher HTML still uses the standard reader."""
    path = d.ROOT / 'config/event-hubs.json'
    return json.loads(path.read_text(encoding='utf-8')).get('scoped_archives', {}).get(url)


def scoped_weekly_rule(url):
    settings = d.ROOT / 'config/event-hubs.json'
    return json.loads(settings.read_text(encoding='utf-8')).get('scoped_weekly_seasons', {}).get(url)


class SeasonPage(HTMLParser):
    """Read the published update stamp and explicit map embeds without loading the embeds."""

    def __init__(self, body):
        super().__init__()
        self.updates = set()
        self.maps = []
        self.feed(body.decode('utf-8', errors='replace'))

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        stamp = values.get('data-last-updated-at-time') or ''
        if re.fullmatch(r'\d{13}', stamp):
            self.updates.add(datetime.fromtimestamp(int(stamp) / 1000, timezone.utc))
        if tag == 'iframe' and values.get('src'):
            url = urlsplit(values['src'])
            if url.scheme == 'https' and url.hostname == 'maps-api-ssl.google.com' and url.path == '/maps':
                self.maps.append((values.get('title'), parse_qs(url.query)))


OPENING = re.compile(r'\b(Friday),? ([A-Za-z]+) (\d{1,2})(?:st|nd|rd|th)?(?:,? (20\d{2}))? '
                     r'\(the day after Thanksgiving\),? and remain open$', re.I)
WEEKLY_HOURS = re.compile(r'^([A-Za-z]+) through ([A-Za-z]+), (.+), until ([A-Za-z]+) '
                          r'(\d{1,2})(?:st|nd|rd|th)?(?:,? (20\d{2}))?\.?$', re.I)


def weekly_schedule(lines, activity, updated_on):
    from unstructured_events import clocks

    statements = []
    for i, line in enumerate(lines[:-1]):
        opening = OPENING.search(line)
        hours = WEEKLY_HOURS.fullmatch(lines[i + 1])
        nearby = ' '.join(lines[max(0, i - 1):i + 2])
        if opening and hours and activity.casefold() in nearby.casefold():
            statements.append((opening, hours, (line, lines[i + 1])))
    if len(statements) != 1:
        raise ValueError('Expected one scoped holiday opening and weekly schedule')
    opening, hours, quotes = statements[0]
    year = updated_on.year
    if (opening[4] and int(opening[4]) != year) or (hours[6] and int(hours[6]) != year):
        raise ValueError('Printed season year conflicts with published update')
    months = list(calendar.month_name)
    weekdays = list(calendar.day_name)
    start = updated_on.replace(month=months.index(opening[2].title()), day=int(opening[3]))
    end = updated_on.replace(month=months.index(hours[4].title()), day=int(hours[5]))
    november = updated_on.replace(month=11, day=1)
    black_friday = november + timedelta(days=(calendar.THURSDAY - november.weekday()) % 7 + 22)
    if start != black_friday or not start - timedelta(days=120) <= updated_on <= end or not 0 < (end - start).days <= 90:
        raise ValueError('Published revision and Thanksgiving anchor do not confirm this season')
    first = weekdays.index(hours[1].title())
    last = weekdays.index(hours[2].title())
    opens, closes = clocks(hours[3])
    if not first <= start.weekday() <= last or not first <= end.weekday() <= last or not opens or not closes:
        raise ValueError('Season dates and hours must agree with the published weekdays')
    return start, end, first, last, opens, closes, quotes


def weekly_map(evidence, name, address):
    point = {}
    label = p.normalized_name(' '.join(address.values()) + ' United States ' + name)
    for title, values in evidence.maps:
        if (title and p.normalized_name(title) != p.normalized_name(name)) or values.get('output') != ['embed']:
            continue
        if [p.normalized_name(q) for q in values.get('q', [])] != [label]:
            continue
        try:
            raw, = values.get('ll', [])
            latitude, longitude = map(float, raw.split(','))
        except ValueError:
            continue
        if -90 <= latitude <= 90 and -180 <= longitude <= 180:
            point[(latitude, longitude)] = values['q'][0]
    if len(point) != 1:
        raise ValueError('Expected one published map for the exact named venue and address')
    return next(iter(point.items()))


def collect_scoped_weekly_season(client, candidate, rule):
    import dynamic_discovery as x
    from event_images import safe_url
    from unstructured_events import VisiblePage

    root = candidate['url']

    def read(url):
        body, meta = client.get(url)
        if x.canonical(meta['url']) != x.canonical(url) or x.domain(url) != x.domain(root):
            raise ValueError('Reviewed season page redirected')
        permission = x.permission_gate(client, body, meta)
        return VisiblePage(body, meta['url']), SeasonPage(body), meta, permission

    home, home_evidence, home_meta, permission = read(root)
    schedule_url, activity_url = (urljoin(root, rule[key]) for key in ('schedule_path', 'activity_path'))
    if not {schedule_url, activity_url}.issubset(url for _, url in home.links):
        raise ValueError('Reviewed season pages are no longer linked')
    schedule, map_evidence, meta, _ = read(schedule_url)
    activity, _, activity_meta, _ = read(activity_url)
    if len(home_evidence.updates) != 1 or home_evidence.updates != map_evidence.updates:
        raise ValueError('Season pages do not share a confirmed published update timestamp')
    zone = ZoneInfo(rule['time_zone'])
    updated_at, = home_evidence.updates
    if updated_at > d.timestamp(home_meta['retrieved_at']) or updated_at > d.timestamp(meta['retrieved_at']):
        raise ValueError('Published update is later than collection')
    updated_on = updated_at.astimezone(zone).date()
    heading = rule['venue_section']
    end_heading = rule['next_section']
    if schedule.lines.count(heading) != 1 or schedule.lines.count(end_heading) != 1:
        raise ValueError('Reviewed venue sections changed')
    scoped = schedule.lines[schedule.lines.index(heading) + 1:schedule.lines.index(end_heading)]
    relevant = ' '.join(scoped)
    if re.search(r'\b(?:closed|postponed|cancell?ed|rain date|weather permitting|sold out)\b', relevant, re.I):
        raise ValueError('Season availability needs manual review')
    start, end, first, last, opens, closes, quotes = weekly_schedule(scoped, rule['schedule_activity'], updated_on)
    if weekly_schedule(home.lines, rule['schedule_activity'], updated_on)[:6] != (start, end, first, last, opens, closes):
        raise ValueError('Official pages disagree on the season schedule')
    name, address = rule['venue_name'], rule['address']
    (latitude, longitude), map_address = weekly_map(map_evidence, name, address)
    if activity.lines.count(rule['activity_section']) != 1:
        raise ValueError('Reviewed on-farm activity section changed')
    anchor = activity.lines.index(rule['activity_section'])
    if rule['activity_text'] not in activity.lines[anchor:anchor + 3] or rule['staff_text'] not in activity.lines[anchor:anchor + 8]:
        raise ValueError('Published visitor activity or staff role changed')
    artwork = {safe_url(image['src'], activity_url) for index, image in activity.images if index == anchor} - {None}
    identity = schedule_url + '#weekly-' + d.digest([name, rule['schedule_activity']])[:24]
    description = rule['activity_text'] + '. ' + rule['staff_text']
    pages = (home_meta, meta, activity_meta)
    rows = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if not first <= day.weekday() <= last:
            continue
        node = {'@type': 'Event', '@id': identity, 'name': rule['title'], 'url': schedule_url,
                'startDate': datetime.combine(day, opens, zone).isoformat(),
                'endDate': datetime.combine(day, closes, zone).isoformat(), 'description': description,
                'location': {'name': name, 'address': address, 'geo': {'latitude': latitude, 'longitude': longitude}}}
        row = x.make_record(node, meta, candidate)
        row.update(category='seasonal', source_categories=['seasonal'], timezone=zone.key,
                   date=day.isoformat(), end_date=day.isoformat(), occurrence_key=day.isoformat(),
                   coordinates_evidence={'verification': 'publisher_map_exact_weekly_venue_address',
                       'map_source': schedule_url, 'address_query': map_address, 'precision': 'published_embed_center'},
                   weekly_season_evidence={'schedule_lines': quotes, 'site_updated_at': updated_at.isoformat(),
                       'year_anchor': 'dated publication and Friday after US Thanksgiving', 'activity_section': rule['activity_section']})
        row['provenance'] = [{**row['provenance'][0], 'source_url': page['url'], 'retrieved_at': page['retrieved_at'],
                              'snapshot': page['snapshot'], 'snapshot_sha256': page['sha256']} for page in pages]
        if len(artwork) == 1:
            row['image_reference'] = {'url': next(iter(artwork)), 'page_url': activity_url,
                                      'method': 'scoped_publisher_activity_image'}
        rows.append(row)
    return rows, permission, [], [page['url'] for page in pages]


def archive_schedule(label, zone):
    label = re.sub(r'\s+,', ',', label)
    date_label, separator, times = label.partition(' | ')
    if not separator:
        span = re.fullmatch(r'([A-Z][a-z]+) (\d{1,2})[-–](\d{1,2}), (20\d{2})', label)
        if not span:
            raise ValueError('Unsupported venue archive schedule')
        month, first, last, year = span.groups()
        start, end = (datetime.strptime(f'{month} {day}, {year}', '%B %d, %Y').date() for day in (first, last))
        if end <= start:
            raise ValueError('Invalid venue archive date range')
        return [(start.isoformat(), end.isoformat())]
    weekday, _, calendar_date = date_label.partition(', ')
    day = datetime.strptime(calendar_date, '%B %d, %Y')
    if day.strftime('%A') != weekday:
        raise ValueError('Published weekday conflicts with date')
    clock = re.fullmatch(r'(\d{1,2}:\d{2})(?: & (\d{1,2}:\d{2}))? ([AP]M)', times)
    if not clock:
        raise ValueError('Unsupported venue archive clock')
    slots = [datetime.strptime(f'{value} {clock[3]}', '%I:%M %p').time() for value in clock.groups()[:2] if value]
    if len(slots) == 2 and slots[1] <= slots[0]:
        raise ValueError('Ambiguous shared meridiem')
    return [(day.replace(hour=slot.hour, minute=slot.minute, tzinfo=zone).isoformat(), None) for slot in slots]


def scoped_venue(client, root, rule):
    from dynamic_discovery import domain
    dataset = rule['point_snapshot']
    d.Evidence().verify([{'snapshot': dataset, 'snapshot_sha256': rule['point_sha256']}])
    mapped = json.loads((d.ROOT / dataset).read_text(encoding='utf-8'))
    point, = [item for item in mapped['places'] if item['external_id'] == rule['point_id']]
    tags = point['tags']
    address = {'streetAddress': tags['addr:housenumber'] + ' ' + tags['addr:street'], 'addressLocality': tags['addr:city'],
               'addressRegion': tags['addr:state'], 'postalCode': tags['addr:postcode']}
    body, proof = client.get(rule['directions_url'])
    directions = re.search(r'<main\b[^>]*>(.*?)</main>', body.decode('utf-8', errors='replace'), re.S)
    normalize = lambda value: ' '.join(re.findall(r'\w+', value.casefold()))
    expected = normalize(rule['venue_name'] + ' ' + ' '.join(address.values()))
    if (point['name'] != rule['venue_name'] or domain(point['website']) != domain(root)
            or domain(proof['url']) != domain(root) or not directions or expected not in normalize(p.clean(directions[1]) or '')):
        raise ValueError('Mapped venue requires an exact official directions-page address match')
    location = {'name': rule['venue_name'], 'address': address,
                'geo': {key: point[key] for key in ('latitude', 'longitude')}}
    evidence = {'verification': 'official_onsite_program_and_exact_mapped_venue',
                'venue_directions': {key: proof[key] for key in ('url', 'snapshot', 'sha256')},
                'map_snapshot': dataset, 'map_snapshot_sha256': rule['point_sha256'],
                'map_feature': 'https://www.openstreetmap.org/' + point['external_id'],
                'map_attribution': '© OpenStreetMap contributors', 'precision': point['precision']}
    return location, evidence


def collect_scoped_archive(client, candidate, rule):
    """Read the named on-site section and bounded first-party special-event links."""
    import dynamic_discovery as x
    from event_images import extract_reference
    root = candidate['url']
    home, home_meta = client.get(root)
    if x.domain(home_meta['url']) != x.domain(root):
        raise ValueError('Calendar redirected to a different publisher')
    permission = x.permission_gate(client, home, home_meta)
    listing, meta = client.get(rule['archive_url'])
    if x.domain(meta['url']) != x.domain(root):
        raise ValueError('On-site archive redirected to a different publisher')
    x.permission_gate(client, listing, meta)
    location, coordinates = scoped_venue(client, root, rule)
    zone = ZoneInfo(rule['time_zone'])
    text = listing.decode('utf-8', errors='replace')
    sections = re.findall(r'<section class="global-archive__post">(.*?)</section>', text, re.S)
    sections = [s for s in sections if (heading := re.search(r'<h2[^>]*>(.*?)</h2>', s, re.S))
                and p.clean(heading[1]) == rule['section']]
    if len(sections) != 1 or rule['venue_statement'] not in (p.clean(text) or ''):
        raise ValueError('Reviewed on-site archive section has changed')
    rows, issues = [], []
    pages = [home_meta['url'], meta['url'], rule['directions_url']]

    def add(title, url, label, description, image, source, html, onsite=True):
        if not title or not label:
            issues.append({'url': url, 'reason': 'Missing event title or schedule'})
            return
        if not onsite or re.search(r'\b(?:off[- ]?site|virtual only|online only|venue change)\b', title + ' ' + (description or ''), re.I):
            issues.append({'name': title, 'reason': 'On-site event location requires review'})
            return
        try:
            for start, end in archive_schedule(label, zone):
                node = {'@type': 'Event', 'name': title, 'url': url, 'startDate': start, 'endDate': end,
                        '_all_day': len(start) == 10, 'description': description, 'location': location, 'image': image}
                row = x.make_record(node, source, candidate)
                if node['_all_day']:
                    row.update(experience_type='limited_time', occurrence_key='')
                row['coordinates_evidence'] = {**coordinates, 'program_evidence': {k: source[k] for k in ('url', 'snapshot', 'sha256')}}
                row['image_reference'] = extract_reference(row, html, source['url'])
                rows.append(row)
        except (ValueError, KeyError, TypeError) as exc:
            issues.append({'name': title, 'reason': str(exc)})

    for card in re.split(r'<div class="global-archive__item">', sections[0])[1:]:
        name = re.search(r'<div class="global-archive__name">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)
        date_label = re.search(r'<div class="global-archive__label">(.*?)</div>', card, re.S)
        if not name or not date_label:
            issues.append({'reason': 'Missing source title or date in archive card'})
            continue
        url = x.canonical(urljoin(meta['url'], name[1]))
        if not url or x.domain(url) != x.domain(root) or not urlsplit(url).path.startswith(tuple(rule['program_paths'])):
            continue
        blurb = re.search(r'<div class="global-archive__text html-content">(.*?)(?:<a\b|</div>)', card, re.S)
        artwork = re.search(r'<img\b[^>]*\bsrc="([^"]+)"', card)
        add(p.clean(name[2]), url, p.clean(date_label[1]), p.clean(blurb[1]) if blurb else None,
            urljoin(meta['url'], artwork[1]) if artwork else None, meta, None)

    # Explicit first-party special events on the same landing page use their own scoped venue proof.
    links = {}
    for href in re.findall(r'<div class="main-carousel__name">\s*<a href="([^"]+)"', home.decode('utf-8', errors='replace')):
        url = x.canonical(urljoin(root, href))
        if url and x.domain(url) == x.domain(root) and urlsplit(url).path.startswith(rule['special_path']):
            links[url] = None
    for url in list(links)[:2]:
        try:
            body, proof = client.get(url)
            if x.domain(proof['url']) != x.domain(root):
                raise ValueError('Special-event page redirected to a different publisher')
            x.permission_gate(client, body, proof)
            pages.append(proof['url'])
            html = body.decode('utf-8', errors='replace')
            main = re.search(r'<main\b[^>]*>(.*?)</main>', html, re.S)
            if not main:
                continue
            title = re.search(r'<h1 class="section__title">(.*?)</h1>', main[1], re.S)
            label = re.search(r'<div class="section__label">(.*?)</div>', main[1], re.S)
            if not title or not label:
                continue
            content = p.clean(main[1]) or ''
            onsite = any(term.casefold() in content.casefold() for term in rule['special_onsite_statements'])
            paragraph = re.search(r'<div class="single-post__descr[^"]*">.*?(<p\b.*?</p>)', main[1], re.S)
            add(p.clean(title[1]), proof['url'], p.clean(label[1]), p.clean(paragraph[1]) if paragraph else None,
                None, proof, html, onsite)
        except (ValueError, RuntimeError, OSError) as exc:
            issues.append({'url': url, 'reason': str(exc)})
    return rows, permission, issues, pages


def feed_nodes(body,meta):
    """ICS and event-specific RSS/Atom extensions, never publication dates."""
    import dynamic_discovery as x
    from icalendar import Calendar
    from datetime import date
    import xml.etree.ElementTree as ET
    text=body.decode('utf-8-sig',errors='replace').lstrip()
    nodes=[];issues=[]
    if 'BEGIN:VCALENDAR' in text[:300]:
        for event in Calendar.from_ical(text.replace('\r\r\n','\r\n')).walk('VEVENT'):
            if any(k in event for k in ('RRULE','RDATE','EXDATE')):
                issues.append('Unsupported recurrence retained for review, not guessed');continue
            start=event.decoded('DTSTART') if 'DTSTART' in event else None
            if start is None:
                issues.append('Calendar entry has no event start');continue
            end=event.decoded('DTEND') if 'DTEND' in event else None
            all_day=isinstance(start,date) and not isinstance(start,datetime)
            # RFC 5545 all-day DTEND is exclusive; preserve the actual last date.
            if all_day and end is not None and not isinstance(end,datetime):end-=timedelta(days=1)
            location={'name':str(event.get('LOCATION',''))}
            if 'GEO' in event:
                geo=event['GEO'];location['geo']={'latitude':geo.latitude,'longitude':geo.longitude}
            nodes.append({'@type':'Event','name':str(event.get('SUMMARY','')),
                'startDate':start.isoformat(),'endDate':end.isoformat() if end else None,
                'description':str(event.get('DESCRIPTION','')),'url':x.canonical(event.get('URL')) or meta['url'],
                'location':location,'_uid':str(event.get('UID','')),'_all_day':all_day,
                '_recurrence_id':str(event.get('RECURRENCE-ID','')),
                'eventStatus':'EventCancelled' if str(event.get('STATUS','')).upper()=='CANCELLED' else 'EventScheduled'})
        return nodes,[],issues
    if not text.startswith('<') or not re.search(r'<(?:\w+:)?(?:rss|feed)\b',text[:1500],re.I):return None
    if re.search(r'<!DOCTYPE|<!ENTITY',text,re.I):return [],[],['DTD/entity XML is not supported']
    try:root=ET.fromstring(text)
    except ET.ParseError:return [],[],['Malformed event feed XML']
    local=lambda tag:tag.rsplit('}',1)[-1].lower()
    entries=[n for n in root.iter() if local(n.tag) in ('item','entry')]
    for item in entries:
        fields={local(n.tag):''.join(n.itertext()) for n in item}
        start=fields.get('dtstart') or fields.get('startdate')
        if not start:
            issues.append({'name':fields.get('title'),'reason':'No explicit event date; publish/update timestamp is not an event date'})
            continue
        url=fields.get('link')
        for child in item:
            if local(child.tag)=='link' and child.get('href') and child.get('rel','alternate')=='alternate':url=child.get('href')
        location={'name':fields.get('location') or fields.get('venue')}
        address={k:fields[v] for k,v in [('streetAddress','address'),('addressLocality','city'),('addressRegion','state'),('postalCode','postalcode')] if fields.get(v)}
        if address:location['address']=address
        if fields.get('lat') and (fields.get('long') or fields.get('lon')):
            location['geo']={'latitude':fields['lat'],'longitude':fields.get('long') or fields['lon']}
        nodes.append({'@type':'Event','name':fields.get('title'),'description':fields.get('description') or fields.get('summary') or fields.get('content'),
            'startDate':start,'endDate':fields.get('dtend') or fields.get('enddate'),
            'url':x.canonical(url) or meta['url'],'location':location,'_uid':fields.get('uid') or fields.get('guid') or fields.get('id'),
            '_all_day':bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}',start)),
            'eventStatus':'EventCancelled' if (fields.get('status') or '').upper()=='CANCELLED' else 'EventScheduled'})
    return nodes,[],issues


def advertised_api(body,meta):
    import dynamic_discovery as x
    class Links(HTMLParser):
        def __init__(self):super().__init__();self.urls=[]
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=='link' and 'alternate' in a.get('rel','').split():self.urls.append(urljoin(meta['url'],a.get('href','')))
    links=Links();links.feed(body.decode('utf-8',errors='replace'))
    return next((u for u in links.urls if x.domain(u)==x.domain(meta['url']) and urlsplit(u).path.rstrip('/').endswith('/wp-json/tribe/events/v1')),None)


def event_nodes(payload):
    nodes=[];issues=[]
    for event in payload.get('events',[]):
        try:
            if not event.get('title') or not event.get('url'):raise ValueError('API event lacks title/permalink')
            node=copy.deepcopy(event.get('json_ld') or {})
            if not isinstance(node,dict):node={}
            flags=[]
            def clock(field):
                utc=event.get('utc_'+field);local=event.get(field)
                a=datetime.fromisoformat(utc) if utc else None
                if a:a=a.replace(tzinfo=timezone.utc) if a.tzinfo is None else a.astimezone(timezone.utc)
                b=datetime.fromisoformat(local) if local and event.get('timezone') else None
                if b:b=b.replace(tzinfo=ZoneInfo(event['timezone'])) if b.tzinfo is None else b.astimezone(ZoneInfo(event['timezone']))
                if a and b and a!=b:flags.append('api_utc_and_local_schedule_conflict')
                value=a or b
                return value.isoformat() if value else None
            start=clock('start_date');end=clock('end_date')
            for key,value in [('startDate',start),('endDate',end)]:
                if value and node.get(key):
                    try:
                        dt=datetime.fromisoformat(str(node[key]).replace('Z','+00:00'))
                        if dt.tzinfo is None or dt!=datetime.fromisoformat(value):flags.append('api_jsonld_schedule_conflict')
                    except ValueError:flags.append('api_jsonld_schedule_conflict')
                if not node.get(key):node[key]=value
            if not node.get('startDate'):raise ValueError('API event lacks an explicit zoned start')
            if event.get('is_virtual'):flags.append('api_explicit_virtual_event')
            if event.get('all_day') and str(node.get('startDate',''))[:10]==str(node.get('endDate',''))[:10]:flags.append('api_all_day_end_semantics_need_review')
            venue=event.get('venue') or {}
            if not isinstance(venue,dict):venue={}
            location={'@type':'Place','name':venue.get('venue'),
                'address':{'streetAddress':venue.get('address'),'addressLocality':venue.get('city'),
                    'addressRegion':venue.get('state') or venue.get('province'),'postalCode':venue.get('zip'),'addressCountry':venue.get('country')}}
            if venue.get('geo_lat') is not None and venue.get('geo_lng') is not None:location['geo']={'latitude':venue['geo_lat'],'longitude':venue['geo_lng']}
            if venue.get('website'):location['sameAs']=venue['website']
            if node.get('location'):
                original=node['location']
                if isinstance(original,dict):
                    if venue.get('website'):original.setdefault('sameAs',venue['website'])
                    # Explicit event JSON-LD wins, but conflicting native venue facts require review.
                    if original.get('name') and location['name'] and p.normalized_name(original['name'])!=p.normalized_name(location['name']):flags.append('api_venue_name_conflict')
                else:flags.append('api_multiple_or_unsupported_event_locations')
            else:node['location']=location
            organizers=event.get('organizer') or []
            if isinstance(organizers,dict):organizers=[organizers]
            if not node.get('organizer'):
                node['organizer']=[{'@type':'Organization','name':o.get('organizer'),'url':o.get('website') or o.get('url')} for o in organizers if isinstance(o,dict)]
            if event.get('website'):node['sameAs']=event['website']
            node.update({'@type':'Event','name':p.clean(event['title']),'url':event['url'],'_uid':event['url'],
                'description':p.clean(event.get('description')),'_extraction':'advertised_public_tec_rest',
                '_all_day':bool(event.get('all_day')),
                '_review_reasons':sorted(set(flags)),'_api_event_id':event.get('id'),'_api_event':event})
            status=event.get('event_status') or {}
            status=status.get('status') if isinstance(status,dict) else status
            if status in ('canceled','cancelled') or event.get('status') in ('canceled','cancelled'):node['eventStatus']='https://schema.org/EventCancelled'
            nodes.append(node)
        except (ValueError,KeyError,TypeError) as exc:issues.append({'name':p.clean(event.get('title')),'reason':str(exc)})
    return nodes,issues


def collect(client,api,window=None,page_limit=3):
    """Finite page investigation budget, never a truncation of fetched event rows."""
    import dynamic_discovery as x
    root,meta=client.get(api);index=json.loads(root)
    route=next((r for name,r in index.get('routes',{}).items() if name.rstrip('/')=='/tribe/events/v1/events' and 'GET' in r.get('methods',[])),None)
    if not route:raise ValueError('Advertised calendar API does not document an events GET route')
    methods=[e for e in route.get('endpoints',[]) if 'GET' in e.get('methods',[])]
    args=next((e.get('args',{}) for e in methods if 'start_date' in e.get('args',{})),{})
    if not all(k in args for k in ('start_date','end_date','page','per_page')):raise ValueError('Calendar route lacks documented date/pagination arguments')
    today=datetime.now(p.NY).date()
    window=window or {'start_date':today.isoformat(),'end_date':(today+timedelta(days=365)).isoformat()}
    per_page=min(100,int(args['per_page'].get('maximum') or 100))
    pages=[];issues=[];page=1;next_url=None
    for _ in range(page_limit):
        url=api.rstrip('/')+'/events?'+urlencode({**window,'page':page,'per_page':per_page})
        try:
            body,proof=client.get(url);x.permission_gate(client,body,proof)
        except x.Budget:
            issues.append('Calendar pagination deferred by shared request/page/time budget');break
        payload=json.loads(body)
        if not isinstance(payload.get('events'),list):raise ValueError('Invalid documented event response')
        nodes,problems=event_nodes(payload);issues.extend(problems)
        if not hasattr(client,'calendar_nodes'):client.calendar_nodes={}
        client.calendar_nodes[proof['sha256']]=nodes
        pages.append((body,proof))
        if not payload['events'] or page>=int(payload.get('total_pages',1)):next_url=None;break
        page+=1
        next_url=api.rstrip('/')+'/events?'+urlencode({**window,'page':page,'per_page':per_page})
    client.calendar_diagnostics=getattr(client,'calendar_diagnostics',[])+[{'api':api,'descriptor_evidence':meta,
        'window':window,'pages_collected':len(pages),'page_budget':page_limit,'next_unfetched_url':next_url,
        'limitation':'Pagination is bounded by page/request/time investigation budgets; every fetched event is considered.'}]
    return pages,issues
