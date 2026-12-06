"""Standalone ERP router; include as app.include_router(router, prefix='/api/v1').

Call Base.metadata.create_all after importing this router. These endpoints are
for a trusted local demo only; payloads and the HMAC convention are illustrative,
not Oracle-certified or a verified Oracle webhook signature protocol. No live calls.
"""
from __future__ import annotations

import hmac
import ipaddress
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.db.erp_models import ERPJob
from app.api.v1.routes.enterprise_mrp import MRPRequest
from app.services import enterprise_erp as service

router = APIRouter(tags=["Enterprise ERP mock"])
RecordType = Literal["estimate", "salesOrder", "bom", "bomRevision", "workOrder", "purchaseOrder", "itemFulfillment"]
Identifier = str


class PushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier = Field(min_length=1, max_length=160)
    record_type: RecordType
    external_id: Identifier = Field(min_length=1, max_length=160)
    payload: dict
    simulate_failures: int = Field(default=0, ge=0, le=4, strict=True)


class ProjectPushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier = Field(min_length=1, max_length=160)
    project: MRPRequest


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_type: RecordType
    external_id: Identifier = Field(min_length=1, max_length=160)
    direction: Literal["local_to_remote", "remote_to_local"]


class WebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: Identifier = Field(min_length=1, max_length=150)
    record_type: RecordType
    external_id: Identifier = Field(min_length=1, max_length=160)
    payload: dict


def call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.ERPError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def validate_webhook(value):
    return WebhookRequest.model_validate(value).model_dump()


@router.get("/enterprise/erp/state")
def state(db: Session = Depends(get_db)):
    return service.state(db)


@router.post("/enterprise/erp/push")
def push(request: PushRequest, db: Session = Depends(get_db)):
    job, replayed = call(service.push, db, request.model_dump())
    return {"job": service.job_view(job), "replayed": replayed}


@router.post("/enterprise/erp/push-project")
def push_project(request: ProjectPushRequest, db: Session = Depends(get_db)):
    project = request.project.model_dump(mode="json", exclude_none=True)
    return call(service.push_project, db, request.idempotency_key, project)


@router.get("/enterprise/erp/jobs")
def jobs(limit: int = Query(default=100, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(ERPJob).order_by(ERPJob.id.desc()).limit(limit)).all()
    return {"jobs": [service.job_view(row) for row in rows]}


# Defined before the parameterized path so this is always the worker endpoint.
@router.post("/enterprise/erp/jobs/process-due")
def process_due(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = call(service.process_due, db, limit)
    return {"processed": [service.job_view(row) for row in rows], "count": len(rows)}


@router.post("/enterprise/erp/jobs/{job_id}/retry")
def retry(job_id: int, db: Session = Depends(get_db)):
    return {"job": service.job_view(call(service.process_job, db, job_id))}


@router.get("/enterprise/erp/drift")
def drift(db: Session = Depends(get_db)):
    return {"drift": service.drift(db)}


@router.post("/enterprise/erp/drift/resolve")
def resolve(request: ResolveRequest, db: Session = Depends(get_db)):
    return {"resolved": call(service.resolve, db, request.record_type, request.external_id, request.direction)}


@router.post("/webhooks/netsuite")
async def webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    return call(service.receive_webhook, db, raw, request.headers.get("X-NetSuite-Signature"),
                os.getenv("NETSUITE_WEBHOOK_SECRET"), validate_webhook)


@router.post("/enterprise/erp/webhook-simulate")
def webhook_simulate(request: Request, body: WebhookRequest, db: Session = Depends(get_db)):
    # Never trust forwarded headers; the actual connection peer must be loopback.
    try:
        loopback = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise HTTPException(status_code=403, detail="Webhook simulation is local-only")
    secret = os.getenv("NETSUITE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Webhook secret is not configured")
    raw = service.canonical(body.model_dump()).encode()
    signature = hmac.new(secret.encode(), raw, "sha256").hexdigest()
    # Use exactly the same signature validation and deduplication path as webhook.
    return call(service.receive_webhook, db, raw, signature, secret, validate_webhook)
