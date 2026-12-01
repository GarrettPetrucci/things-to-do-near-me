"""Loopback-admin-only preview/approval routes. Existing Origin guard applies."""
import asyncio
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,ConfigDict,Field
import event_db as d
import source_onboarding as onboarding
import refresh_all

router=APIRouter(prefix='/api/admin/onboarding',tags=['local source administration'])


class Preview(BaseModel):
    model_config=ConfigDict(extra='forbid')
    url:str=Field(min_length=8,max_length=2048)
    mode:Literal['source','event']


class Approval(BaseModel):
    model_config=ConfigDict(extra='forbid')
    approved:Literal[True]


@router.post('/preview')
async def preview(payload:Preview):
    def run():
        with d.connect() as conn:
            return onboarding.inspect(conn,payload.url,payload.mode)
    try:return await asyncio.to_thread(run)
    except ValueError as exc:raise HTTPException(422,str(exc)) from None
    except (OSError,RuntimeError):raise HTTPException(503,'Source preview unavailable; no source was activated') from None


@router.post('/{token}/approve')
def approve(token:UUID,payload:Approval):
    try:
        with d.connect() as conn:return onboarding.approve(conn,token,payload.approved)
    except ValueError as exc:raise HTTPException(409,str(exc)) from None
    except refresh_all.Overlap:raise HTTPException(409,'A refresh is running; approval can be retried after it finishes') from None


@router.get('/{token}')
def stored_preview(token:UUID):
    with d.connect() as conn:
        row=conn.execute('SELECT * FROM source_onboarding_previews WHERE id=%s',(token,)).fetchone()
    if not row:raise HTTPException(404,'Preview not found')
    return {**onboarding.public_preview(token,row['payload']),'approved_at':row['approved_at'],'result':row['result']}
