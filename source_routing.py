"""Evidence-based publisher routing. Coverage observations are not service boundaries."""
import event_db as d
from backend.map_view import distance_miles


def assess(conn,latitude,longitude,radius,plan=None):
    if plan is None:
        from refresh_all import source_plan
        plan,_=source_plan(conn)
    connected={item['source']['id'] for item in plan}
    points={};sources=conn.execute('SELECT * FROM sources ORDER BY base_url').fetchall()
    for row in conn.execute('''SELECT DISTINCT es.source_id,e.latitude,e.longitude,e.id,e.coordinates_evidence
        FROM event_sources es JOIN events e ON e.id=es.event_id
        WHERE e.latitude IS NOT NULL AND e.longitude IS NOT NULL AND e.coordinates_evidence IS NOT NULL''').fetchall():
        points.setdefault(row['source_id'],[]).append({'latitude':row['latitude'],'longitude':row['longitude'],
            'event_id':str(row['id']),'evidence_type':'published_or_verified_event_location'})
    for row in conn.execute('SELECT source_base_url,latitude,longitude,evidence FROM verified_venues').fetchall():
        source=next((s for s in sources if s['base_url']==row['source_base_url']),None)
        if source:points.setdefault(source['id'],[]).append({'latitude':row['latitude'],'longitude':row['longitude'],
            'evidence_type':'verified_associated_venue','provenance':row['evidence']})
    result=[]
    for source in sources:
        observed=points.get(source['id'],[])
        nearest=min((distance_miles(latitude,longitude,p['latitude'],p['longitude']) for p in observed),default=None)
        if not source['enabled'] or source['metadata'].get('quality_hold'):state='disabled_or_quality_hold'
        elif nearest is None:state='unknown_geographic_coverage'
        elif nearest<=radius:state='relevant_observed_locations'
        else:state='outside_observed_locations'
        result.append({'source_id':source['id'],'publisher':source['publisher'],'url':source['base_url'],
            'calendar_url':source['metadata'].get('calendar_url'),'source_type':source['metadata'].get('connector'),
            'enabled':source['enabled'],'permissions':source['access_limitations'],
            'last_successful_refresh':source['last_successful_refresh'],'event_yield':source['collection_statistics'],
            'decision':state,'nearest_observed_miles':nearest,'coverage_points':len(observed),
            'refresh_eligible':source['id'] in connected and state=='relevant_observed_locations',
            'coverage_evidence':'Existing coordinate-backed event locations / verified venue associations; not publisher headquarters',
            'scope_warning':'Observed locations do not establish complete publisher service coverage or event eligibility.'})
    relevant=sum(r['decision']=='relevant_observed_locations' for r in result)
    refreshable=sum(r['refresh_eligible'] for r in result)
    return {'origin':{'latitude':latitude,'longitude':longitude},'radius':radius,'sources':result,
        'relevant_count':relevant,'connected_count':refreshable,'coverage_gap':not refreshable,
        'message':"We haven't connected local event publishers for this area yet. Other available live listings may still appear." if not refreshable else 'Sources selected using documented event and venue locations. Individual events must fall within the selected radius.'}


def filter_plan(conn,plan,preferences,radius=None):
    routing=assess(conn,preferences['latitude'],preferences['longitude'],preferences['radius'] if radius is None else radius,plan)
    allowed={r['url'] for r in routing['sources'] if r['refresh_eligible']}
    reasons={r['url']:r['decision'] for r in routing['sources']}
    return ([item for item in plan if item['source']['base_url'] in allowed],
            [{'source':item['source']['base_url'],'reason':'geographic_routing:'+reasons[item['source']['base_url']]} for item in plan if item['source']['base_url'] not in allowed],routing)
