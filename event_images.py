"""Small image-metadata layer. Extraction is not permission; no fetch occurs during ingestion."""
from datetime import datetime,timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit,urljoin,urldefrag
from urllib.request import Request,build_opener
import event_db as d

PERMISSIONS=d.ROOT/'config/image-permissions.json'
MIMES={'image/jpeg','image/png','image/webp','image/gif','image/avif'}


def safe_url(url,base=''):
    if not isinstance(url,str) or not url.strip():return None
    url=urljoin(base,url.strip());parts=urlsplit(url)
    if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password:return None
    if parts.hostname.lower() in ('localhost','127.0.0.1','::1'):return None
    return urldefrag(url)[0]


def experience_url(row):
    url=safe_url(row.get('source_url'))
    if not url:return None
    return re.sub(r'/20\d\d-\d\d-\d\d/?$','',url.rstrip('/'))


def image_value(value):
    if isinstance(value,list):
        return next((v for item in value if (v:=image_value(item))),None)
    if isinstance(value,dict):return image_value(value.get('contentUrl') or value.get('url'))
    return value if isinstance(value,str) else None


class PageImages(HTMLParser):
    def __init__(self,html):super().__init__();self.meta={};self.images=[];self.feed(html)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='meta':self.meta[(attrs.get('property') or attrs.get('name') or '').lower()]=attrs.get('content')
        if tag=='img' and attrs.get('itemprop')=='image':self.images.append(attrs)


def extract_reference(row,html=None,page_url=None):
    node=row.get('source_jsonld') or {}
    image=image_value(node.get('image'))
    if image:
        if node.get('_scoped_card_image_page'):
            origin=page_url or node['_scoped_card_image_page']
            return {'url':safe_url(image,origin),'method':'scoped_event_card_image','page_url':origin}
        return {'url':safe_url(image,page_url or row['source_url']),'method':'schema_event_image','page_url':page_url or row['source_url']}
    if row.get('image_reference'):return row['image_reference']
    # Only an exact event page can supply OG/Twitter/itemprop fallback. Never a calendar's site-wide banner.
    if html and safe_url(page_url)==safe_url(node.get('url') or row.get('source_url')):
        page=PageImages(html)
        for field in ('og:image','twitter:image','twitter:image:src'):
            if page.meta.get(field):return {'url':safe_url(page.meta[field],page_url),'method':field,'page_url':page_url}
        if page.images:return {'url':safe_url(page.images[0].get('src'),page_url),'method':'event_page_img_itemprop','page_url':page_url}
    return {'url':None,'method':'none','page_url':page_url or row['source_url']}


def permission_for(url,event_url,policies=None):
    policies=policies or json.loads(PERMISSIONS.read_text(encoding='utf-8'))
    permission=policies.get('approved_images',{}).get(url,{})
    if permission.get('use')=='external_embed' and permission.get('event_url')==event_url and permission.get('evidence_url') and permission.get('attribution'):
        return permission
    return {}


def reference_evidence(row):
    """Preserve ImageObject claims; claims alone do not authorize display."""
    reference=extract_reference(row)
    value=(row.get('source_jsonld') or {}).get('image')
    objects=value if isinstance(value,list) else [value]
    selected=next((v for v in objects if isinstance(v,dict) and safe_url(image_value(v))==reference.get('url')),{})
    return {**reference,'declared_license':selected.get('license'),
        'declared_creator':selected.get('creator') or selected.get('copyrightHolder'),
        'declared_credit':selected.get('creditText') or selected.get('copyrightNotice'),
        'source_evidence':row.get('provenance',[]),
        'permission_status':'approved_rule_requires_validation' if permission_for(reference.get('url'),experience_url(row)) else 'permission_not_established',
        'approved_for_display':False}


def metadata(row,policies=None):
    page=experience_url(row);reference=extract_reference(row)
    url=reference.get('url');permission=permission_for(url,page,policies)
    # Exact experience binding; a performer photograph is never a generic title guess.
    policies=policies if policies is not None else json.loads(PERMISSIONS.read_text(encoding='utf-8'))
    if not permission:
        subject=[(u,r) for u,r in policies.get('approved_images',{}).items()
            if r.get('image_type')=='performer_photo' and r.get('event_url')==page
            and r.get('subject_name') and re.search(r'\b'+re.escape(r['subject_name'])+r'\b',str(row.get('name') or row.get('title') or ''),re.I)
            and all(r.get(k) for k in ('creator','title','license','license_url','evidence_url','attribution'))]
        if len(subject)==1:
            url=subject[0][0];permission=permission_for(url,page,policies)
            reference={'url':url,'method':'reviewed_licensed_performer_photo','page_url':permission['evidence_url']}
    status='validation_pending' if permission else 'permission_pending'
    reason='Explicit embedding permission recorded; URL/MIME verification required' if permission else 'Embedding/reuse permission not established'
    if not url:status,reason='missing','No event-specific image reference in the collected metadata'
    elif re.search(r'(?:^|[/_\-])logo(?:[._\-]|$)|favicon|tracking|pixel',urlsplit(url).path,re.I):status,reason='rejected','Suspected generic logo/utility image; event-specific visual review required'
    return {'id':d.digest([row['source_url'].split('/')[2].removeprefix('www.'),page])[:32],
        'publisher':urlsplit(row['source_url']).hostname.removeprefix('www.'),'event_url':page,
        'image_url':url,'alt_text':row.get('name') or row.get('title'),'attribution':permission.get('attribution'),
        'source_page_url':reference.get('page_url') or row['source_url'],'verification_status':status,'reason':reason,
        'permission':permission,'provenance':{'method':reference['method'],'source_evidence':row.get('provenance',[]),
            'publisher_image_claims':row.get('image_reference') or reference_evidence(row)},
        'display_mode':permission.get('display_mode','contain'),'observed_at':max([p['retrieved_at'] for p in row.get('provenance',[]) if p.get('retrieved_at')] or [row['discovered_at']])}


def venue_metadata(rule):
    """One licensed photograph per exact venue; event artwork stays in its own row."""
    required=('image_url','source_url','creator','title','license','license_url','evidence_url','attribution','approved_on')
    if rule.get('use')!='external_embed' or rule.get('image_type')!='venue_photo' or not all(rule.get(k) for k in required):
        raise ValueError('Incomplete venue photograph permission')
    if not all(safe_url(rule[k]) for k in ('image_url','source_url','license_url','evidence_url')) or not all(rule.get('venue',{}).get(k) for k in ('name','address','city')):
        raise ValueError('Venue identity and permission URLs are required')
    permission={k:v for k,v in rule.items() if k not in ('publishers','http_evidence','identity_review','approved_on')}
    permission['event_url']=rule['source_url']
    return {'id':d.digest(['venue_photo',rule['source_url'],rule['venue']])[:32],
        'publisher':urlsplit(rule['source_url']).hostname,'event_url':rule['source_url'],
        'image_url':rule['image_url'],'alt_text':rule['venue']['name']+' — venue photograph, not the event',
        'attribution':rule['attribution'],'source_page_url':rule['source_url'],
        'verification_status':'validation_pending','reason':'Explicit photo license and venue identity reviewed; HTTP validation required',
        'permission':permission,'provenance':{'method':'reviewed_licensed_venue_photo','venue':rule['venue'],
            'identity_review':rule.get('identity_review'),'metadata_snapshot':rule.get('metadata_snapshot','data/image-evidence/phase3g/commons-metadata.json'),
            'http_evidence':rule.get('http_evidence')},'display_mode':'contain','observed_at':rule['approved_on']+'T00:00:00+00:00'}


def _store_metadata(conn,data):
    data={**data,'metadata_hash':d.digest(data)}
    old=conn.execute('SELECT * FROM event_images WHERE id=%s FOR UPDATE',(data['id'],)).fetchone()
    changed=not old or old['metadata_hash']!=data['metadata_hash']
    if old and old['permission']==data['permission']:
        previous=d.timestamp(str(old['observed_at']));incoming=d.timestamp(data['observed_at'])
        if previous>incoming or previous==incoming and old['metadata_hash']>=data['metadata_hash']:changed=False
    if changed:
        if old and old['image_url']==data['image_url'] and old['permission']==data['permission'] and old['verification_status']=='verified':
            data.update(verification_status='verified',reason=old['reason'],content_type=old['content_type'])
        fields=list(data)
        values=[d.Jsonb(data[k]) if k in ('permission','provenance') else data[k] for k in fields]
        conn.execute('INSERT INTO event_images('+','.join(fields)+') VALUES ('+','.join(['%s']*len(fields))+') ON CONFLICT(id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in fields if k!='id')+',last_checked_at=now()',values)
    return int(changed)


def matching_venue_rule(event,source_url,policies=None):
    policies=policies if policies is not None else json.loads(PERMISSIONS.read_text(encoding='utf-8'))
    host=urlsplit(source_url).hostname or ''
    norm=lambda v:' '.join(str(v or '').casefold().split())
    matches=[r for r in policies.get('approved_venue_photos',[]) if host.removeprefix('www.') in r.get('publishers',[])
        and all(norm(event.get(field))==norm(r['venue'].get(key)) and norm(event.get(field)) for field,key in [('venue','name'),('address','address'),('city','city')])]
    return matches[0] if len(matches)==1 else None


def _venue_image(conn,event,source_url):
    rule=matching_venue_rule(event,source_url)
    if not rule:return None
    media=conn.execute('SELECT * FROM event_images WHERE id=%s',(venue_metadata(rule)['id'],)).fetchone()
    return media if public_image(media) else None


def store(conn,event_id,row):
    data=metadata(row);changed=_store_metadata(conn,data)
    candidate=conn.execute('SELECT * FROM event_images WHERE id=%s',(data['id'],)).fetchone()
    target=data['id']
    if not public_image(candidate):
        event=conn.execute('SELECT venue,address,city FROM events WHERE id=%s',(event_id,)).fetchone()
        fallback=_venue_image(conn,event or {},row['source_url'])
        if fallback:target=fallback['id']
    linked=conn.execute('UPDATE events SET image_id=%s WHERE id=%s AND image_id IS DISTINCT FROM %s',(target,event_id,target)).rowcount
    return changed+linked


def link_venue_photo(conn,event_id,source_url):
    """Link existing events without inspecting more artwork or replacing verified event artwork."""
    event=conn.execute('SELECT venue,address,city,image_id FROM events WHERE id=%s',(event_id,)).fetchone()
    if not event:return 0
    current=conn.execute('SELECT * FROM event_images WHERE id=%s',(event['image_id'],)).fetchone() if event['image_id'] else None
    if public_image(current) and current['permission'].get('image_type','event_artwork') in ('event_artwork','experience_photo','performer_photo'):return 0
    fallback=_venue_image(conn,event,source_url)
    if not fallback:return 0
    return conn.execute('UPDATE events SET image_id=%s WHERE id=%s AND image_id IS DISTINCT FROM %s',(fallback['id'],event_id,fallback['id'])).rowcount


def _permitted(media):
    permission=media.get('permission') or {}
    if permission.get('use')!='external_embed' or permission.get('event_url')!=media.get('event_url') or not permission.get('evidence_url') or not permission.get('attribution'):return False
    if permission.get('image_type')=='venue_photo' and not all(permission.get(k) for k in ('creator','title','license','license_url','venue')):return False
    if permission.get('image_type')=='performer_photo' and not all(permission.get(k) for k in ('creator','title','license','license_url','subject_name')):return False
    return True


def verify_approved(conn,image):
    if image['verification_status']!='validation_pending' or not _permitted(image):return False
    # Metadata permission is reviewed first; never download/rehost bytes or bypass denied requests.
    from dynamic_discovery import public_target
    from nj_discovery import NoRedirect
    try:
        public_target(image['image_url'])
        with build_opener(NoRedirect).open(Request(image['image_url'],method='HEAD',headers={'User-Agent':'ThingsToDoNearMe/0.3 (authorized image metadata check)'}),timeout=10) as response:
            mime=response.headers.get_content_type()
            if mime not in MIMES:raise ValueError('Unsupported/non-image MIME: '+mime)
        status,reason='verified','Source identity, explicit embedding permission, and image MIME verified'
    except (OSError,ValueError) as exc:status,reason,mime='rejected',str(exc).splitlines()[0],None
    conn.execute('UPDATE event_images SET verification_status=%s,reason=%s,content_type=%s,last_checked_at=now() WHERE id=%s',(status,reason,mime,image['id']))
    return status=='verified'


def public_image(media):
    if not media or media.get('verification_status')!='verified' or media.get('content_type') not in MIMES or not safe_url(media.get('image_url')):return None
    if not _permitted(media):return None
    permission=media.get('permission') or {}
    return {'url':media['image_url'],'source_url':media['source_page_url'],'alt':media['alt_text'],
        'attribution':media['attribution'],'display_mode':media['display_mode'],'status':'verified',
        'type':permission.get('image_type','event_artwork'),'title':permission.get('title'),
        'creator':permission.get('creator'),'license':permission.get('license'),'kind':permission.get('media_kind'),
        'license_url':permission.get('license_url'),'changes':permission.get('changes'),
        'checked_at':media.get('last_checked_at')}
