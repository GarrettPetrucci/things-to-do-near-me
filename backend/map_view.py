"""Map presentation of already-qualified catalog groups; no external requests or writes."""
import math
from urllib.parse import urlencode
from fastapi import HTTPException


def distance_miles(lat1,lon1,lat2,lon2):
    phi1,phi2=map(math.radians,[lat1,lat2])
    a=math.sin((phi2-phi1)/2)**2+math.cos(phi1)*math.cos(phi2)*math.sin(math.radians(lon2-lon1)/2)**2
    return 3958.7613*2*math.asin(math.sqrt(min(1,a)))


def validate_nearby(lat,lon,radius):
    values=(lat,lon,radius)
    if all(v is None for v in values):return None
    if any(v is None or not math.isfinite(v) for v in values) or not -90<=lat<=90 or not -180<=lon<=180 or not 0<radius<=1000:
        raise HTTPException(422,'Supply a valid temporary latitude, longitude, and positive nearby radius together')
    return {'latitude':lat,'longitude':lon,'radius_miles':radius}


def directions_url(lat,lon):
    if lat is None or lon is None or not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:return None
    return 'https://www.google.com/maps/dir/?'+urlencode({'api':1,'destination':str(lat)+','+str(lon)})


def map_payload(feed):
    locations={};excluded=[]
    for order,item in enumerate(feed['items']):
        lat,lon=item.get('latitude'),item.get('longitude')
        if not item.get('coordinate_verification') or not directions_url(lat,lon):
            excluded.append(item['key']);continue
        # Exact published coordinate pairs, never a rounded/synthetic cluster centroid.
        key=(lat,lon)
        if key not in locations:locations[key]={'key':str(lat)+','+str(lon),'latitude':lat,'longitude':lon,'experiences':[]}
        locations[key]['experiences'].append({**item,'browse_order':order,'directions_url':directions_url(lat,lon)})
    markers=list(locations.values())
    return {k:v for k,v in feed.items() if k!='items'}|{'markers':markers,'marker_count':len(markers),
        'mapped_experience_count':sum(len(m['experiences']) for m in markers),'excluded_map_group_keys':excluded,
        'grouping':'Exact coordinates; one representative first qualifying performance point per existing experience group'}
