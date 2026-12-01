"""Offline venue reuse with explicit event relationship and snapshot provenance."""
import copy
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
import event_db as d
import prototype as p


def norm(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').casefold())


def register_osm_source(conn, record):
    """Verify one saved publisher/place relationship; never fetch or geocode here.

    The existing source table must already contain this publisher. A map website
    tag alone is insufficient: the publisher must name the same venue and full
    address in its own saved structured data. Existing venue policies win.
    """
    import dynamic_discovery as discovery
    from nj_discovery import Page
    parent=record['raw'].get('discovery_parent')
    if not parent:return None
    row=conn.execute('''SELECT p.*,c.canonical_url,c.permission_status,c.state AS candidate_state
        FROM discovery_candidates c JOIN discovered_places p ON p.id=c.place_id
        WHERE c.canonical_url=%s''',(parent,)).fetchone()
    if not row or row['provider']!='OpenStreetMap' or row['coordinate_precision']!='mapped_node':return None
    if not re.fullmatch(r'node/\d+',row['external_id']):return None
    if discovery.domain(parent)!=discovery.domain(record['base_url']) or discovery.domain(row['official_website'] or '')!=discovery.domain(parent):return None
    # On first ingestion the inspector supplies its permission assessment; saved
    # legacy records can use the already-active registry assessment instead.
    allowed={'public_robots_allowed_no_linked_terms_found','robots_and_linked_terms_checked_no_prohibition_found'}
    permission=record['raw'].get('source_permission',{}).get('status')
    if permission not in allowed and not (row['candidate_state']=='active' and row['permission_status'] in allowed):return None
    tags=row['tags'];street=' '.join([tags.get('addr:housenumber',''),tags.get('addr:street','')]).strip()
    city=tags.get('addr:city');state=tags.get('addr:state');postal=tags.get('addr:postcode')
    if not all([tags.get('addr:housenumber'),tags.get('addr:street'),city,state,postal]):return None
    if row['latitude'] is None or row['longitude'] is None:return None
    address=', '.join([street,city,state,postal])
    try:body,meta=discovery.Client(offline=True).raw(parent)
    except (RuntimeError,ValueError,OSError):return None
    if discovery.domain(meta['url'])!=discovery.domain(parent):return None
    matches=[]
    for node in Page(body.decode('utf-8',errors='replace')).nodes():
        kind=node.get('@type');kinds=kind if isinstance(kind,list) else [kind]
        if not kind or any(isinstance(k,str) and k.endswith('Event') for k in kinds):continue
        if norm(node.get('name') or node.get('legalName'))!=norm(row['name']):continue
        official=node.get('address')
        if isinstance(official,dict):
            matched=(norm(official.get('streetAddress'))==norm(street) and norm(official.get('addressLocality'))==norm(city) and
                norm(official.get('addressRegion'))==norm(state) and norm(official.get('postalCode'))==norm(postal))
        else:matched=norm(official)==norm(address)
        if matched:matches.append(node)
    if not matches:return None
    # This schema represents one verified venue per publisher. Multiple mapped
    # venue points for the same website need review, not an arbitrary selection.
    others=conn.execute("SELECT id,name,official_website,latitude,longitude FROM discovered_places WHERE provider='OpenStreetMap' AND coordinate_precision='mapped_node' AND official_website IS NOT NULL").fetchall()
    if any(r['id']!=row['id'] and discovery.domain(r['official_website'])==discovery.domain(parent) and
           (r['latitude'],r['longitude'])!=(row['latitude'],row['longitude']) for r in others):return None
    evidence={'place_id':row['id'],'osm_identity':row['external_id'],'official_website':row['official_website'],
        'coordinate_precision':'osm_mapped_node_not_surveyed_or_geocoded','osm_tags':tags,'osm_provenance':row['provenance'],
        'publisher_evidence':{'source_url':meta['url'],'snapshot':meta['snapshot'],'sha256':meta['sha256'],
            'retrieved_at':meta['retrieved_at'],'structured_venue':matches[0]},
        'verification':'publisher_name_and_full_address_agree_with_mapped_node'}
    policy={'relationship':'osm_official_website_explicit_event_location','street':street,'postal_code':postal}
    conn.execute('''INSERT INTO verified_venues(source_base_url,name,address,city,state,latitude,longitude,evidence,policy)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(source_base_url) DO NOTHING''',
        (record['base_url'],row['name'],address,city,state,row['latitude'],row['longitude'],d.Jsonb(evidence),d.Jsonb(policy)))
    saved=conn.execute('SELECT * FROM verified_venues WHERE source_base_url=%s',(record['base_url'],)).fetchone()
    if any(saved[k]!=expected for k,expected in [('name',row['name']),('address',address),('city',city),('state',state),('latitude',row['latitude']),('longitude',row['longitude'])]):return None
    return saved


def osm_relationship(record,venue):
    """Only scoped event facts establish on-site attendance, never a site footer."""
    import dynamic_discovery as discovery
    raw=record['raw'];node=raw.get('source_jsonld') or {}
    d.Evidence().verify(record['evidence'])
    nodes=[node];proof=[]
    # Existing detail snapshots are supplemental evidence. Matching the same
    # title/start is mandatory; site-wide business nodes are intentionally ignored.
    try:
        body,meta=discovery.Client(offline=True).raw(raw['source_url'])
        from nj_discovery import Page
        for detail in Page(body.decode('utf-8',errors='replace')).nodes():
            kinds=detail.get('@type',[]);kinds=kinds if isinstance(kinds,list) else [kinds]
            if not any(k and k.endswith('Event') for k in kinds):continue
            name=norm(p.clean(detail.get('name')))
            if name not in (norm(node.get('name')),norm(str(node.get('name',''))+' '+venue['name'])):continue
            if d.timestamp(detail.get('startDate'))!=d.timestamp(node.get('startDate')):continue
            proof.append({'source_url':meta['url'],'snapshot':meta['snapshot'],'sha256':meta['sha256'],'event_node':detail})
            if detail.get('endDate') and node.get('endDate') and d.timestamp(detail['endDate'])!=d.timestamp(node['endDate']):
                return 'review','conflicting_detail_schedule',proof
            nodes.append(detail)
    except (RuntimeError,ValueError,TypeError,OSError):pass
    matched=False
    for scoped in nodes:
        text=' '.join(str(scoped.get(k) or '') for k in ('name','description'))
        if re.search(r'\b(?:online|virtual|off[- ]site|webinar)\b|\bnot at\b|\baway from\b',text,re.I):return 'review','online_or_offsite_event',proof
        if re.search('Online|Mixed',str(scoped.get('eventAttendanceMode',''))):return 'review','online_or_mixed_attendance',proof
        location=scoped.get('location') or {}
        if isinstance(location,str):location={'name':location}
        if not isinstance(location,dict):return 'review','ambiguous_multiple_or_unsupported_locations',proof
        if location.get('@type')=='VirtualLocation':return 'review','virtual_event_location',proof
        address=location.get('address') or {};name=location.get('name')
        if name and norm(name)!=norm(venue['name']):return 'review','conflicting_event_venue',proof
        if isinstance(address,dict):
            street=address.get('streetAddress');city=address.get('addressLocality')
            for field,expected in [('streetAddress',venue['policy']['street']),('addressLocality',venue['city']),('addressRegion',venue['state']),('postalCode',venue['policy']['postal_code'])]:
                if address.get(field) and norm(address[field])!=norm(expected):return 'review','conflicting_event_address',proof
            address_match=bool(street and city)
        else:
            if address and norm(address)!=norm(venue['address']):return 'review','conflicting_event_address',proof
            address_match=bool(address)
        geo=location.get('geo') or {}
        if geo:
            try:agrees=abs(float(geo['latitude'])-venue['latitude'])<=0.00001 and abs(float(geo['longitude'])-venue['longitude'])<=0.00001
            except (ValueError,TypeError,KeyError):agrees=False
            if not agrees:return 'review','conflicting_event_coordinates',proof
        if name or address_match:matched=True
    return ('located','explicit_event_location_matches_verified_source_venue',proof) if matched else ('review','no_explicit_event_venue_evidence',proof)


def saved_publisher_venues():
    """Read already collected venue points; never fetch, geocode, or infer city centroids."""
    import json
    from nj_discovery import Page
    points={}
    for folder in ('data/entertainment-cache','data/dynamic-discovery/cache'):
        for metadata in (d.ROOT/folder).glob('*.json'):
            meta=json.loads(metadata.read_text(encoding='utf-8'))
            if meta.get('status')!=200 or 'visitsomersetnj.org'!=urlsplit(meta.get('url','')).hostname:continue
            snapshot=meta.get('snapshot')
            path=d.ROOT/snapshot if snapshot else metadata.with_suffix('.html')
            if not path.exists():continue
            body=path.read_bytes()
            if hashlib.sha256(body).hexdigest()!=meta.get('sha256'):raise ValueError('Publisher venue snapshot hash mismatch')
            for node in Page(body.decode('utf-8',errors='replace')).nodes():
                geo=node.get('geo') or {};address=node.get('address') or {}
                if node.get('@type')!='Place' or not isinstance(address,dict):continue
                if not all([node.get('name'),address.get('streetAddress'),address.get('addressLocality'),geo.get('latitude'),geo.get('longitude')]):continue
                key=(norm(p.clean(node['name'])),norm(address['streetAddress']),norm(address['addressLocality']))
                point={'name':p.clean(node['name']),'address':', '.join(str(address[k]) for k in ('streetAddress','addressLocality','addressRegion','postalCode') if address.get(k)),
                    'street':address['streetAddress'],'city':address['addressLocality'],'state':address.get('addressRegion') or 'NJ',
                    'latitude':float(geo['latitude']),'longitude':float(geo['longitude']),
                    'evidence':{'source_url':meta['url'],'snapshot':str(path.relative_to(d.ROOT)),'sha256':meta['sha256'],
                        'structured_venue':node,'precision':'publisher_venue_point_unspecified_accuracy'}}
                points.setdefault(key,[]).append(point)
    # Conflicting published points require review, not an arbitrary pick.
    return [values[0] for values in points.values() if len({(p['latitude'],p['longitude']) for p in values})==1]


def resolve_saved_publisher_venue(record,points):
    """Require venue name (or full street) AND city in this event's own evidence."""
    if record['base_url']!='https://visitsomersetnj.org':return record,'unsupported_publisher'
    raw=record['raw'];d.Evidence().verify(raw.get('provenance',[]))
    text=p.clean(str(raw.get('name',''))+' '+str(raw.get('description',''))) or ''
    if re.search(r'\bvirtual\b|\boff[- ]site\b|\bonline event\b|\bnot at\b|\baway from\b',text,re.I):return record,'offsite_or_virtual'
    matches=[point for point in points if norm(point['city']) in norm(text) and
        (norm(point['name']) in norm(text) or norm(point['street']) in norm(text))]
    if len(matches)!=1:return record,'no_unique_explicit_venue_and_city_match'
    point=matches[0];result=copy.deepcopy(record)
    result['facts'].update(venue=point['name'],address=point['address'],city=point['city'],state=point['state'],
        latitude=point['latitude'],longitude=point['longitude'],coordinates_evidence={
            'verification':'saved_publisher_venue_exact_event_name_or_street_and_city','location_overlay':True,
            'event_payload_hash':record['payload_hash'],'matched_event_address':point['address'],
            'venue_evidence':point['evidence'],'event_evidence':record['evidence'],
            'relationship_evidence':text})
    result['facts_hash']=d.digest(result['facts'])
    return result,'matched_explicit_event_venue_and_city'


def relationship(raw, venue):
    """A publisher association alone never establishes an event's venue."""
    node = raw.get('source_jsonld') or {}
    title = p.clean(node.get('name') or raw.get('name')) or ''
    if re.search(r'gift (?:cards?|certificates?)|\bmerchandise\b|^membership\b', title, re.I):
        return 'rejected', 'non_activity_merchandise'
    desc = p.clean(node.get('description') or '') or ''
    if re.search(r'\boff[- ]site\b|\bvirtual\b|\bonline event\b|\bat another venue\b|\bnot at\b|\baway from\b', desc, re.I):
        return 'review', 'possible_offsite_or_virtual'
    location = node.get('location') or {}
    if not isinstance(location, dict):return 'review', 'unsupported_location'
    address = location.get('address') or {}
    street = address.get('streetAddress') if isinstance(address, dict) else address
    if street and norm(street) not in norm(venue['address']):return 'review', 'conflicting_event_address'
    if isinstance(address,dict) and address.get('addressLocality') and norm(address['addressLocality'])!=norm(venue['city']):return 'review','conflicting_event_city'
    geo=location.get('geo') or {}
    if geo and (geo.get('latitude') is None or geo.get('longitude') is None or
                abs(float(geo['latitude'])-venue['latitude'])>0.00001 or abs(float(geo['longitude'])-venue['longitude'])>0.00001):
        return 'review','conflicting_event_coordinates'
    if location.get('name') and norm(location['name']) != norm(venue['name']):return 'review', 'conflicting_event_venue'
    policy = venue['policy']
    found = False
    for evidence in raw.get('provenance', []):
        snapshot = evidence.get('snapshot')
        if not snapshot:continue
        path = d.ROOT / snapshot
        metadata = path.with_suffix('.json')
        if not metadata.exists():continue
        import json
        meta = json.loads(metadata.read_text(encoding='utf-8'))
        if meta.get('url') != policy['calendar_url']:continue
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != evidence['snapshot_sha256'] or meta.get('sha256') != evidence['snapshot_sha256']:raise ValueError('Calendar evidence hash mismatch')
        text = p.clean(re.sub(r'<(script|style)\b.*?</\1>', ' ', body.decode('utf-8'), flags=re.S|re.I))
        if policy['calendar_statement'] not in text:continue
        # Re-parse the scoped snapshot: title, URL and exact start must identify this event.
        import dynamic_discovery as discovery
        for candidate in discovery.parse_nodes(body, meta)[0]:
            if (p.clean(candidate.get('name')) == title and
                candidate.get('url') == node.get('url') and
                candidate.get('startDate') == node.get('startDate')):found = True
    if not found:return 'review', 'no_scoped_calendar_membership_evidence'
    if policy['relationship'] == 'explicit_brewery_description':
        if not re.search(r'(?:at|to|in|the) (?:the )?(?:Flounder(?: Brewing(?: Co\.)?)?|Barn)\b', desc, re.I):
            return 'review', 'calendar_only_no_explicit_onsite_description'
    return 'located', 'scoped_venue_calendar_and_onsite_context'


def enrich_record(conn, record):
    venue = conn.execute('SELECT * FROM verified_venues WHERE source_base_url=%s', (record['base_url'],)).fetchone()
    generic=venue and venue['policy']['relationship']=='osm_official_website_explicit_event_location'
    if not venue or generic:
        # upsert creates the publisher first; preview callers may not have one yet.
        registered=None
        if conn.execute('SELECT id FROM sources WHERE base_url=%s',(record['base_url'],)).fetchone():
            registered=register_osm_source(conn,record)
        if registered:venue=registered
        elif generic:
            result=copy.deepcopy(record)
            reason='source_venue_evidence_unavailable_or_conflicting'
            result['facts']['review_reasons']=sorted(set(result['facts']['review_reasons']+[reason]))
            result['facts']['requires_review']=True;result['facts_hash']=d.digest(result['facts'])
            return result,{'venue_id':venue['id'],'state':'review','evidence':{'reason':reason,'event_payload_hash':record['payload_hash'],'source_evidence':record['evidence']}}
    if not venue:return record, None
    generic=venue['policy']['relationship']=='osm_official_website_explicit_event_location'
    if generic:state,reason,supplemental=osm_relationship(record,venue)
    else:state,reason=relationship(record['raw'],venue);supplemental=[]
    result = copy.deepcopy(record)
    facts = result['facts']
    evidence = {'venue_id': venue['id'], 'reason': reason, 'event_payload_hash': record['payload_hash'],
                'source_evidence': record['evidence'], 'venue_evidence': venue['evidence']}
    if generic:evidence['event_location_evidence']=supplemental
    if state == 'located':
        facts.update(venue=venue['name'], address=venue['address'], city=venue['city'], state=venue['state'],
                     latitude=venue['latitude'], longitude=venue['longitude'],
                     coordinates_evidence={'verification': 'verified_venue_reuse', **evidence})
    elif state == 'rejected' or generic and state=='review':
        facts['review_reasons'] = sorted(set(facts['review_reasons'] + [reason]))
        facts['requires_review'] = True
    desc = p.clean((record['raw'].get('source_jsonld') or {}).get('description')) or ''
    clock_range = re.search(r'\b(\d{1,2}):(\d{2})\s*(?:to|[-–])\s*\d{1,2}:\d{2}\s*([ap])\.?m\.?', desc, re.I)
    if clock_range and facts['starts_at']:
        hour,minute,period=clock_range.groups()
        visible=(int(hour)%12+(12 if period.lower()=='p' else 0),int(minute))
        local=d.timestamp(facts['starts_at']).astimezone(d.ZoneInfo('America/New_York'))
        if visible!=(local.hour,local.minute):
            facts['review_reasons']=sorted(set(facts['review_reasons']+['description_time_range_conflicts_with_calendar_start']))
            facts['requires_review']=True
    # Theater JSON-LD sometimes encodes office hours, conflicting with visible show times.
    if venue['policy']['relationship'] == 'theater_productions':
        clocks = re.findall(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b', desc, re.I)
        if clocks and facts['starts_at']:
            local = d.timestamp(facts['starts_at']).astimezone(d.ZoneInfo('America/New_York'))
            hours = {(int(h) % 12 + (12 if ap.lower() == 'pm' else 0), int(m or 0)) for h,m,ap in clocks}
            if len(hours) != 1 or (local.hour,local.minute) not in hours:
                facts['review_reasons'] = sorted(set(facts['review_reasons'] + ['publisher_visible_time_conflicts_with_structured_time']))
                facts['requires_review'] = True
    result['facts_hash'] = d.digest(facts)
    return result, {'venue_id':venue['id'], 'state':state, 'evidence':evidence}


def save_resolution(conn, event_id, resolution):
    if not resolution:return
    conn.execute('''INSERT INTO event_venue_resolutions(event_id,venue_id,state,evidence) VALUES (%s,%s,%s,%s)
        ON CONFLICT(event_id) DO UPDATE SET venue_id=excluded.venue_id,state=excluded.state,
        evidence=excluded.evidence,checked_at=now() WHERE
        (event_venue_resolutions.venue_id,event_venue_resolutions.state,event_venue_resolutions.evidence)
        IS DISTINCT FROM (excluded.venue_id,excluded.state,excluded.evidence)''',
        (event_id,resolution['venue_id'],resolution['state'],d.Jsonb(resolution['evidence'])))
