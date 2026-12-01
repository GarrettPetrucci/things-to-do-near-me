"""Profile-owned itinerary CRUD; catalog records are referenced, never changed."""
from __future__ import annotations
from datetime import date,time,timedelta
import json
from typing import Literal
from uuid import UUID,uuid4
import event_db as d
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,ConfigDict,Field,model_validator

router=APIRouter(prefix='/api/plans')
Slot=Literal['morning','afternoon','evening','unscheduled']
Status=Literal['tentative','confirmed']


def local_profile():
    from backend.app import PROFILE
    return PROFILE


class PlanInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=160)
    start_date:date
    end_date:date
    @model_validator(mode='after')
    def valid(self):
        self.name=self.name.strip()
        if not self.name:raise ValueError('Plan name is required')
        if not 0<=(self.end_date-self.start_date).days<=365:raise ValueError('Choose an ordered date range of at most 366 days')
        return self


class ItemInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:Literal['custom','event']='custom'
    event_id:UUID|None=None
    visit_date:date
    slot:Slot='unscheduled'
    title:str|None=Field(default=None,max_length=200)
    custom_time:time|None=None
    location:str|None=Field(default=None,max_length=500)
    notes:str=Field(default='',max_length=8000)
    status:Status='tentative'


class ItemPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    visit_date:date|None=None
    slot:Slot|None=None
    position:int|None=Field(default=None,ge=0)
    title:str|None=Field(default=None,max_length=200)
    custom_time:time|None=None
    location:str|None=Field(default=None,max_length=500)
    notes:str|None=Field(default=None,max_length=8000)
    status:Status|None=None


def owned(conn,plan_id,lock=False):
    plan=conn.execute('SELECT * FROM itineraries WHERE id=%s AND profile_id=%s'+(' FOR UPDATE' if lock else ''),(plan_id,local_profile())).fetchone()
    if not plan:raise HTTPException(404,'Plan not found')
    return plan


def as_date(value):return value if isinstance(value,date) else date.fromisoformat(value)


def validate_visit(event,day,slot):
    kind=event['experience_type']
    start=as_date(event['start_date']) if event.get('start_date') else None
    end=as_date(event['end_date']) if event.get('end_date') else None
    if kind=='scheduled' and not event.get('all_day'):
        if not event.get('starts_at'):raise HTTPException(409,'This performance has no verified start time')
        local=d.timestamp(str(event['starts_at'])).astimezone(d.ZoneInfo(event['time_zone']))
        expected='morning' if local.hour<12 else 'afternoon' if local.hour<17 else 'evening'
        if day!=local.date():raise HTTPException(409,'Fixed performance must stay on '+local.date().isoformat())
        if slot not in (expected,'unscheduled'):raise HTTPException(409,'The published start time belongs in '+expected+'; choose that slot or Unscheduled')
    elif kind=='scheduled':
        if not start or not start<=day<(end or start+timedelta(days=1)):raise HTTPException(409,'Choose a date within the published all-day event period')
    elif kind=='limited_time':
        if not start or not end or not start<=day<=end:raise HTTPException(409,'Choose a visit date within the verified exhibition period')
    elif kind=='ongoing':
        if start and day<start or end and day>end:raise HTTPException(409,'Visit date falls outside the published validity period')


def validate_item(plan,item):
    if not plan['start_date']<=item['visit_date']<=plan['end_date']:raise HTTPException(409,'Activity date does not fit this plan; select another plan or edit its date range')
    if item['kind']=='event':validate_visit(item['event_snapshot'],item['visit_date'],item['slot'])
    else:
        if not item['title'] or not item['title'].strip():raise HTTPException(422,'Activity title is required')
        item['title']=item['title'].strip()
        if item.get('custom_time') and item['custom_time'].tzinfo:raise HTTPException(422,'Use a local time without a timezone offset; plan times are Eastern')


def reorder(conn,plan_id,eid,day,slot,index=None):
    ids=[r['id'] for r in conn.execute('SELECT id FROM itinerary_items WHERE itinerary_id=%s AND visit_date=%s AND slot=%s AND id<>%s ORDER BY position,id',(plan_id,day,slot,eid)).fetchall()]
    if index is not None:ids.insert(min(index,len(ids)),eid)
    elif conn.execute('SELECT 1 FROM itinerary_items WHERE id=%s AND visit_date=%s AND slot=%s',(eid,day,slot)).fetchone():ids.append(eid)
    for position,item_id in enumerate(ids):conn.execute('UPDATE itinerary_items SET position=%s WHERE id=%s',(position,item_id))


def view(conn,plan):
    from backend.app import catalog
    items=conn.execute('SELECT * FROM itinerary_items WHERE itinerary_id=%s ORDER BY visit_date,slot,position,id',(plan['id'],)).fetchall()
    groups=catalog(conn) if any(i['event_id'] for i in items) else {}
    linked={e['id']:(g['key'],e) for g in groups.values() for e in g['events']}
    for item in items:
        item['event_group_key']=None;item['warning']=None
        if not item['event_id']:continue
        key,event=linked.get(item['event_id'],(None,None));item['event_group_key']=key
        if event:
            item['current_event_status']=event['status']
            old=item['event_snapshot']
            # Normalize timestamp formatting before comparing snapshots with PostgreSQL objects.
            changed=any((d.timestamp(str(event[k])) if event[k] else None)!=(d.timestamp(old[k]) if old.get(k) else None) for k in ('starts_at','ends_at')) or any(str(event[k])!=str(old.get(k)) for k in ('start_date','end_date'))
            if changed:item['warning']='The publisher schedule has changed since this was added. Review the linked event; your planned date was retained.'
            elif not event['eligible']:item['warning']='This event no longer qualifies for the upcoming feed. Check its source; the itinerary item was retained.'
        if item['event_snapshot']['experience_type']=='ongoing':item['warning']=' '.join(filter(None,[item['warning'],'Tentative visit only; opening hours and availability are not confirmed.']))
    return {**plan,'items':items}


@router.get('')
def list_plans():
    with d.connect() as conn:return conn.execute('''SELECT p.*,(SELECT count(*) FROM itinerary_items i WHERE i.itinerary_id=p.id) AS item_count
        FROM itineraries p WHERE profile_id=%s ORDER BY start_date,id''',(local_profile(),)).fetchall()


@router.post('')
def create_plan(payload:PlanInput):
    with d.connect() as conn:
        plan=conn.execute('INSERT INTO itineraries(id,profile_id,name,start_date,end_date) VALUES (%s,%s,%s,%s,%s) RETURNING *',(uuid4(),local_profile(),payload.name,payload.start_date,payload.end_date)).fetchone()
        return view(conn,plan)


@router.get('/{plan_id}')
def get_plan(plan_id:UUID):
    with d.connect() as conn:return view(conn,owned(conn,plan_id))


@router.put('/{plan_id}')
def update_plan(plan_id:UUID,payload:PlanInput):
    with d.connect() as conn:
        owned(conn,plan_id,True)
        if conn.execute('SELECT 1 FROM itinerary_items WHERE itinerary_id=%s AND (visit_date<%s OR visit_date>%s)',(plan_id,payload.start_date,payload.end_date)).fetchone():raise HTTPException(409,'Move or remove out-of-range activities before changing these plan dates')
        plan=conn.execute('UPDATE itineraries SET name=%s,start_date=%s,end_date=%s,updated_at=now() WHERE id=%s RETURNING *',(payload.name,payload.start_date,payload.end_date,plan_id)).fetchone()
        return view(conn,plan)


@router.delete('/{plan_id}')
def delete_plan(plan_id:UUID,confirmed:bool=False):
    if not confirmed:raise HTTPException(409,'Confirm deletion of this plan and its itinerary items')
    with d.connect() as conn:
        owned(conn,plan_id,True);conn.execute('DELETE FROM itineraries WHERE id=%s',(plan_id,))
    return {'deleted':True}


@router.post('/{plan_id}/items')
def add_item(plan_id:UUID,payload:ItemInput):
    with d.connect() as conn:
        plan=owned(conn,plan_id,True);values=payload.model_dump();values['event_snapshot']=None
        if payload.kind=='event':
            if not payload.event_id:raise HTTPException(422,'Select an event performance')
            event=conn.execute('''SELECT e.*,eligible_event(e,now(),30) AND EXISTS(SELECT 1 FROM event_sources es JOIN sources s ON s.id=es.source_id
                WHERE es.event_id=e.id AND s.enabled) AS available FROM events e WHERE e.id=%s''',(payload.event_id,)).fetchone()
            if not event or not event['available']:raise HTTPException(409,'This event is unavailable or in review; choose a currently eligible performance')
            sources=conn.execute('''SELECT es.external_id,es.occurrence_key,es.original_url,s.publisher FROM event_sources es JOIN sources s ON s.id=es.source_id WHERE es.event_id=%s''',(payload.event_id,)).fetchall()
            snapshot={k:event[k] for k in ('id','title','experience_type','starts_at','ends_at','start_date','end_date','all_day','time_zone','status','venue','address','coordinates_evidence')}
            snapshot['sources']=sources
            values.update(title=event['title'][:200],location=event['address'],custom_time=None,status='tentative',event_snapshot=json.loads(d.dump(snapshot)))
        elif payload.event_id:raise HTTPException(422,'Custom activities cannot reference a catalog event')
        validate_item(plan,values)
        eid=uuid4()
        conn.execute('''INSERT INTO itinerary_items(id,itinerary_id,kind,event_id,title,visit_date,slot,position,custom_time,location,notes,status,event_snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s)''',(eid,plan_id,values['kind'],values['event_id'],values['title'],values['visit_date'],values['slot'],values['custom_time'],values['location'],values['notes'],values['status'],d.Jsonb(values['event_snapshot']) if values['event_snapshot'] else None))
        reorder(conn,plan_id,eid,values['visit_date'],values['slot'])
        conn.execute('UPDATE itineraries SET updated_at=now() WHERE id=%s',(plan_id,))
        return view(conn,owned(conn,plan_id))


@router.patch('/{plan_id}/items/{item_id}')
def edit_item(plan_id:UUID,item_id:UUID,payload:ItemPatch):
    with d.connect() as conn:
        plan=owned(conn,plan_id,True)
        old=conn.execute('SELECT * FROM itinerary_items WHERE id=%s AND itinerary_id=%s',(item_id,plan_id)).fetchone()
        if not old:raise HTTPException(404,'Activity not found')
        changes=payload.model_dump(exclude_unset=True);position=changes.pop('position',None)
        if old['kind']=='event' and any(k in changes for k in ('title','custom_time','location','status')):raise HTTPException(422,'Published event facts are read-only; edit date within its verified period, slot, or personal notes')
        if any(changes.get(k,'present') is None for k in ('visit_date','slot','notes','status')):raise HTTPException(422,'Date, slot, notes and status cannot be null')
        values={**old,**changes};validate_item(plan,values)
        if changes:
            conn.execute('UPDATE itinerary_items SET '+','.join(k+'=%s' for k in changes)+',updated_at=now() WHERE id=%s',list(values[k] for k in changes)+[item_id])
        moved=(old['visit_date'],old['slot'])!=(values['visit_date'],values['slot'])
        if moved or position is not None:
            if moved:reorder(conn,plan_id,item_id,old['visit_date'],old['slot'])
            reorder(conn,plan_id,item_id,values['visit_date'],values['slot'],position)
        conn.execute('UPDATE itineraries SET updated_at=now() WHERE id=%s',(plan_id,))
        return view(conn,owned(conn,plan_id))


@router.delete('/{plan_id}/items/{item_id}')
def remove_item(plan_id:UUID,item_id:UUID):
    with d.connect() as conn:
        owned(conn,plan_id,True)
        old=conn.execute('DELETE FROM itinerary_items WHERE id=%s AND itinerary_id=%s RETURNING *',(item_id,plan_id)).fetchone()
        if not old:raise HTTPException(404,'Activity not found')
        reorder(conn,plan_id,item_id,old['visit_date'],old['slot'])
        conn.execute('UPDATE itineraries SET updated_at=now() WHERE id=%s',(plan_id,))
        return view(conn,owned(conn,plan_id))
