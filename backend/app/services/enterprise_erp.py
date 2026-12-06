"""Persistent, mock-only ERP lifecycle and event processing.

Record payloads are illustrative NetSuite-shaped objects, NOT Oracle-certified
schemas. Suggested shapes (externalId on each record is illustrative):
  estimate: {externalId, entity:{id}, item:{items:[{item:{id},quantity}]}}
  salesOrder: {externalId, createdFrom:{id}, entity:{id}, item:{items:[...]}}
  bom: {externalId, name, assemblyItem:{id}}
  bomRevision: {externalId, billOfMaterials:{id}, component:{items:[...]}}
  workOrder: {externalId, assemblyItem:{id}, quantity, operationTask:{items:
      [{sequence, name, status}]}, wip:{issued, completed}}
  purchaseOrder: {externalId, entity:{id}, item:{items:[...]}}
  itemFulfillment: {externalId, createdFrom:{id}, shipping:{eWayBill, lrNumber}}
The contents are user-provided examples, not independently verified ERP facts.
No network calls or credentials are used in this module.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import date, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.erp_models import ERPEvent, ERPJob, ERPProjectChild, ERPProjectPush, ERPRecord, utcnow

RECORD_TYPES = {"estimate", "salesOrder", "bom", "bomRevision", "workOrder", "purchaseOrder", "itemFulfillment"}
MAX_ATTEMPTS = 5
BASE_DELAY_SECONDS = 5
MAX_DELAY_SECONDS = 300


class ERPError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message
        super().__init__(message)


def canonical(value) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ERPError(422, "Payload must be finite JSON") from exc


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def iso(value):
    return value.isoformat(timespec="microseconds") + "Z" if value else None


def event(db: Session, kind: str, record_type: str, external_id: str, details=None):
    db.add(ERPEvent(event_id="internal:" + uuid.uuid4().hex, event_type=kind,
                    record_type=record_type, external_id=external_id,
                    details_json=canonical(details or {})))


def get_record(db: Session, side: str, record_type: str, external_id: str):
    return db.scalar(select(ERPRecord).where(ERPRecord.side == side,
        ERPRecord.record_type == record_type, ERPRecord.external_id == external_id))


def put_record(db: Session, side: str, record_type: str, external_id: str, payload_json: str):
    row = get_record(db, side, record_type, external_id)
    if row is None:
        row = ERPRecord(side=side, record_type=record_type, external_id=external_id, payload_json=payload_json)
        db.add(row)
    else:
        row.payload_json = payload_json
        row.updated_at = utcnow()
    return row


def record_view(row: ERPRecord) -> dict:
    return {"record_type": row.record_type, "external_id": row.external_id,
            "payload": json.loads(row.payload_json), "updated_at": iso(row.updated_at)}


def job_view(row: ERPJob) -> dict:
    return {"id": row.id, "idempotency_key": row.idempotency_key,
            "record_type": row.record_type, "external_id": row.external_id,
            "payload": json.loads(row.payload_json), "status": row.status,
            "attempts": row.attempts, "max_attempts": row.max_attempts,
            "next_attempt_at": iso(row.next_attempt_at), "last_error": row.last_error,
            "created_at": iso(row.created_at), "updated_at": iso(row.updated_at)}


def event_view(row: ERPEvent) -> dict:
    return {"id": row.id, "event_id": row.event_id, "event_type": row.event_type,
            "record_type": row.record_type, "external_id": row.external_id,
            "details": json.loads(row.details_json), "created_at": iso(row.created_at)}


def push(db: Session, request: dict) -> tuple[ERPJob, bool]:
    payload_json = canonical(request["payload"])
    request_hash = digest(canonical({"record_type": request["record_type"],
        "external_id": request["external_id"], "payload": request["payload"],
        "simulate_failures": request["simulate_failures"]}).encode())
    existing = db.scalar(select(ERPJob).where(ERPJob.idempotency_key == request["idempotency_key"]))
    if existing:
        if not hmac.compare_digest(existing.request_hash, request_hash):
            raise ERPError(409, "Idempotency key already used with a different request")
        return existing, True
    job = ERPJob(idempotency_key=request["idempotency_key"], request_hash=request_hash,
        record_type=request["record_type"], external_id=request["external_id"],
        payload_json=payload_json, simulate_failures=request["simulate_failures"],
        status="queued", attempts=0, max_attempts=MAX_ATTEMPTS, next_attempt_at=utcnow())
    try:
        db.add(job)
        # Claim key before mutating local state; a conflicting transaction rolls back all.
        db.flush()
        put_record(db, "local", job.record_type, job.external_id, payload_json)
        event(db, "queued", job.record_type, job.external_id, {"job_id": job.id})
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.scalar(select(ERPJob).where(ERPJob.idempotency_key == request["idempotency_key"]))
        if existing:
            if not hmac.compare_digest(existing.request_hash, request_hash):
                raise ERPError(409, "Idempotency key already used with a different request") from exc
            return existing, True
        raise
    except Exception:
        db.rollback()
        raise
    # Queue is durable even if the process stops before this immediate attempt.
    return process_job(db, job.id, require_due=True), False


def process_job(db: Session, job_id: int, require_due=True) -> ERPJob:
    try:
        return _process_job(db, job_id, require_due)
    except Exception:
        db.rollback()
        raise


def _process_job(db: Session, job_id: int, require_due=True) -> ERPJob:
    now = utcnow()
    # Claim, modify mock remote state and persist outcome in one transaction. No
    # persistent 'processing' lease is needed; rollback makes the job retryable.
    claimed = db.execute(update(ERPJob).where(ERPJob.id == job_id,
        ERPJob.status == "queued", ERPJob.next_attempt_at <= now).values(
        status="processing", updated_at=now).execution_options(synchronize_session=False)).rowcount
    if not claimed:
        db.rollback()
        row = db.get(ERPJob, job_id)
        if not row:
            raise ERPError(404, "Job not found")
        if require_due:
            raise ERPError(409, "Job is not queued and due")
        return row
    db.expire_all()
    row = db.get(ERPJob, job_id)
    row.attempts += 1
    local = get_record(db, "local", row.record_type, row.external_id)
    if local is None or local.payload_json != row.payload_json:
        row.status, row.next_attempt_at, row.last_error = "superseded", None, "Local record changed before sync"
    elif row.attempts <= row.simulate_failures:
        row.last_error = "Simulated transient mock failure"
        if row.attempts >= row.max_attempts:
            row.status, row.next_attempt_at = "failed", None
        else:
            row.status = "queued"
            row.next_attempt_at = now + timedelta(seconds=min(MAX_DELAY_SECONDS, BASE_DELAY_SECONDS * (2 ** (row.attempts - 1))))
    else:
        put_record(db, "remote", row.record_type, row.external_id, row.payload_json)
        row.status, row.next_attempt_at, row.last_error = "succeeded", None, None
    row.updated_at = now
    event(db, "attempt_" + row.status, row.record_type, row.external_id,
          {"job_id": row.id, "attempt": row.attempts})
    db.commit()
    return row


def process_due(db: Session, limit: int = 50) -> list[ERPJob]:
    ids = list(db.scalars(select(ERPJob.id).where(ERPJob.status == "queued",
        ERPJob.next_attempt_at <= utcnow()).order_by(ERPJob.next_attempt_at, ERPJob.id).limit(limit)))
    processed = []
    for job_id in ids:
        try:
            processed.append(process_job(db, job_id, require_due=True))
        except ERPError as exc:
            if exc.status not in (404, 409):
                raise
    return processed


def state(db: Session) -> dict:
    rows = db.scalars(select(ERPRecord).order_by(ERPRecord.record_type, ERPRecord.external_id)).all()
    events = db.scalars(select(ERPEvent).order_by(ERPEvent.id.desc()).limit(200)).all()
    return {"local": [record_view(r) for r in rows if r.side == "local"],
            "remote": [record_view(r) for r in rows if r.side == "remote"],
            "events": [event_view(e) for e in events]}


def drift(db: Session) -> list[dict]:
    rows = db.scalars(select(ERPRecord)).all()
    pairs = {}
    for row in rows:
        pairs.setdefault((row.record_type, row.external_id), {})[row.side] = row.payload_json
    return [{"record_type": key[0], "external_id": key[1],
             "local": json.loads(pair["local"]) if "local" in pair else None,
             "remote": json.loads(pair["remote"]) if "remote" in pair else None}
            for key, pair in sorted(pairs.items()) if pair.get("local") != pair.get("remote")]


def resolve(db: Session, record_type: str, external_id: str, direction: str) -> dict:
    source, dest = ("local", "remote") if direction == "local_to_remote" else ("remote", "local")
    row = get_record(db, source, record_type, external_id)
    if row is None:
        raise ERPError(404, "Source record not found")
    put_record(db, dest, record_type, external_id, row.payload_json)
    event(db, "drift_resolved", record_type, external_id, {"direction": direction})
    db.commit()
    return {"record_type": record_type, "external_id": external_id, "direction": direction}


def receive_webhook(db: Session, raw: bytes, signature: str | None, secret: str | None, validate):
    # Mock HMAC protocol only; this is not a verified Oracle signature protocol.
    if not secret:
        raise ERPError(503, "Webhook secret is not configured")
    if not signature:
        raise ERPError(401, "Missing signature")
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    supplied = signature.removeprefix("sha256=")
    if len(supplied) != 64 or not supplied.isascii() or not hmac.compare_digest(expected, supplied):
        raise ERPError(401, "Invalid signature")
    try:
        body = json.loads(raw)
        payload = validate(body)
    except Exception as exc:
        raise ERPError(422, "Invalid webhook body") from exc
    body_hash = digest(raw)
    key = "webhook:" + payload["event_id"]
    existing = db.scalar(select(ERPEvent).where(ERPEvent.event_id == key))
    if existing:
        if not hmac.compare_digest(existing.body_hash or "", body_hash):
            raise ERPError(409, "Webhook event ID reused with different body")
        return {"event_id": payload["event_id"], "duplicate": True, "applied": False}
    try:
        db.add(ERPEvent(event_id=key, event_type="webhook_received", record_type=payload["record_type"],
                        external_id=payload["external_id"], body_hash=body_hash, details_json="{}"))
        db.flush()
        put_record(db, "remote", payload["record_type"], payload["external_id"], canonical(payload["payload"]))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.scalar(select(ERPEvent).where(ERPEvent.event_id == key))
        if existing:
            if not hmac.compare_digest(existing.body_hash or "", body_hash):
                raise ERPError(409, "Webhook event ID reused with different body") from exc
            return {"event_id": payload["event_id"], "duplicate": True, "applied": False}
        raise
    return {"event_id": payload["event_id"], "duplicate": False, "applied": True}


def _project_plan(project: dict, simulation: dict, parent_key: str):
    """Turn actual simulation outputs into a frozen, explicitly illustrative plan.

    We do not invent customer IDs, purchase orders, inventory, dispatches or
    completion. Each scheduled routing operation maps to one mock work order.
    Quantities are MRP's yield-adjusted operation input, not promised output.
    """
    import math

    inputs, operations = simulation.get('inputs'), simulation.get('operations')
    if not isinstance(inputs, dict) or not isinstance(operations, list) or not operations:
        raise ERPError(422, 'MRP produced no scheduled operations; cannot create mock work orders')
    alerts = simulation.get('alerts')
    zones = simulation.get('zones')
    if not isinstance(alerts, list) or not isinstance(zones, list):
        raise ERPError(422, 'MRP did not return usable alerts and zones')
    if any(a.get('code') == 'missing_routing' for a in alerts if isinstance(a, dict)):
        raise ERPError(422, 'MRP reported missing routing; project cannot be safely mapped')
    try:
        if not isinstance(inputs['project_name'], str) or not inputs['project_name'].strip():
            raise ValueError('missing project name')
        date.fromisoformat(inputs['installation_date'])
        line_items = []
        for zone in inputs['zones']:
            for line in zone['items']:
                q = float(line['quantity'])
                if not math.isfinite(q) or q <= 0 or not line['sku_code']:
                    raise ValueError('invalid sales order item')
                line_items.append({'item': {'id': line['sku_code']}, 'quantity': q,
                                   'zone': zone['name'], 'finish': line.get('finish'),
                                   'dimensions': line.get('dimensions')})
        if not line_items:
            raise ValueError('no sales order items')
        for op in operations:
            if not all(isinstance(op.get(k), str) and op[k].strip() for k in ('sku_code', 'plant_code', 'work_center')):
                raise ValueError('operation item, plant or work center is missing')
            if isinstance(op.get('sequence'), bool) or not isinstance(op.get('sequence'), int):
                raise ValueError('operation sequence is invalid')
            for field in ('quantity', 'hours'):
                value = op.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                    raise ValueError('operation quantity or hours is invalid')
            if (isinstance(op.get('capacity_shortfall_hours'), bool) or
                not isinstance(op.get('capacity_shortfall_hours'), (int, float)) or
                not math.isfinite(op['capacity_shortfall_hours']) or op['capacity_shortfall_hours'] > 1e-8 or
                op['capacity_shortfall_hours'] < 0):
                raise ValueError('operation has insufficient or unknown capacity')
            start, end = date.fromisoformat(op['start_date']), date.fromisoformat(op['end_date'])
            if start > end or not isinstance(op.get('late'), bool) or not isinstance(op.get('daily_hours'), list) or not op['daily_hours']:
                raise ValueError('operation schedule is incomplete')
            days, scheduled_hours = set(), 0.0
            for day in op['daily_hours']:
                d = date.fromisoformat(day['date'])
                hrs = day['hours']
                if d < start or d > end or d in days or isinstance(hrs, bool) or not isinstance(hrs, (int, float)) or not math.isfinite(hrs) or hrs <= 0:
                    raise ValueError('operation daily allocation is invalid')
                days.add(d)
                scheduled_hours += hrs
            if min(days) != start or max(days) != end or not math.isclose(scheduled_hours, op['hours'], rel_tol=1e-8, abs_tol=1e-8):
                raise ValueError('operation daily allocation does not match its schedule')
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ERPError(422, f'MRP schedule cannot be safely mapped: {exc}') from exc
    token = digest(parent_key.encode())
    so_external = f'MOCK-PROJECT-SO-{token}'
    children = [{
        'record_type': 'salesOrder', 'external_id': so_external,
        'idempotency_key': f'project:{token}:salesOrder',
        'payload': {'externalId': so_external, 'projectName': inputs['project_name'],
                    'shipDate': inputs['installation_date'], 'item': {'items': line_items},
                    'memo': 'Illustrative local mock; customer is not provided by the MRP request.'},
    }]
    for i, op in enumerate(operations, start=1):
        external = f'MOCK-PROJECT-WO-{token}-{i}'
        children.append({'record_type': 'workOrder', 'external_id': external,
            'idempotency_key': f'project:{token}:workOrder:{i}',
            'payload': {'externalId': external, 'createdFrom': {'id': so_external},
                        'assemblyItem': {'id': op['sku_code']}, 'location': {'id': op['plant_code']},
                        'quantity': op['quantity'], 'startDate': op['start_date'], 'endDate': op['end_date'],
                        'quantityBasis': 'MRP yield-adjusted operation input',
                        'operationTask': {'items': [{'sequence': op['sequence'],
                            'workCenter': {'id': op['work_center']}, 'hours': op['hours'],
                            'dailyHours': op['daily_hours'], 'late': op['late'],
                            'capacityShortfallHours': op['capacity_shortfall_hours']}]},
                        'wip': {'issued': 0, 'completed': 0, 'note': 'Illustrative planned mock, not actual WIP'},
                        'memo': 'One illustrative mock work order per simulated routing operation; no dispatch.'}})
    return {'alerts': alerts, 'zones': zones}, children


def push_project(db: Session, idempotency_key: str, project: dict) -> dict:
    """Freeze an actual MRP result once, then create individually idempotent jobs.

    Partial failure is intentional: each child push commits independently. An
    identical replay uses the frozen plan and may resume a previously uncreated
    child, but never re-runs a queued/completed job or changes its payload.
    """
    request_hash = digest(canonical(project).encode())
    row = db.scalar(select(ERPProjectPush).where(ERPProjectPush.idempotency_key == idempotency_key))
    replayed = row is not None
    if row is None:
        # Lazy import keeps this mock service independently importable. MRP is
        # read-only, and no child writes occur until the plan is fully validated.
        from app.services.mrp_engine import simulate_mrp
        try:
            simulation = simulate_mrp(db, project)
        except ValueError as exc:
            db.rollback()
            raise ERPError(422, f'MRP simulation rejected project: {exc}') from exc
        blockers, plan = _project_plan(project, simulation, idempotency_key)
        row = ERPProjectPush(idempotency_key=idempotency_key, request_hash=request_hash,
                             blockers_json=canonical(blockers))
        try:
            db.add(row)
            db.flush()
            for position, item in enumerate(plan):
                db.add(ERPProjectChild(project_push_id=row.id, position=position,
                    record_type=item['record_type'], external_id=item['external_id'],
                    idempotency_key=item['idempotency_key'], payload_json=canonical(item['payload'])))
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            row = db.scalar(select(ERPProjectPush).where(ERPProjectPush.idempotency_key == idempotency_key))
            if row is None:
                raise
            replayed = True
            if not hmac.compare_digest(row.request_hash, request_hash):
                raise ERPError(409, 'Project idempotency key already used with a different project') from exc
        except Exception:
            db.rollback()
            raise
    if not hmac.compare_digest(row.request_hash, request_hash):
        raise ERPError(409, 'Project idempotency key already used with a different project')
    project_id = row.id
    child_ids = list(db.scalars(select(ERPProjectChild.id).where(ERPProjectChild.project_push_id == project_id)
                                .order_by(ERPProjectChild.position)))
    for child_id in child_ids:
        child = db.get(ERPProjectChild, child_id)
        req = {'idempotency_key': child.idempotency_key, 'record_type': child.record_type,
               'external_id': child.external_id, 'payload': json.loads(child.payload_json), 'simulate_failures': 0}
        try:
            push(db, req)
        except Exception as exc:
            db.rollback()
            child = db.get(ERPProjectChild, child_id)
            # Restrict unexpected exception details; do not echo secrets/SQL.
            child.last_error = exc.message if isinstance(exc, ERPError) else 'Mock job could not be created or processed'
            db.commit()
        else:
            child = db.get(ERPProjectChild, child_id)
            child.last_error = None
            db.commit()
    db.expire_all()
    row = db.get(ERPProjectPush, project_id)
    children = db.scalars(select(ERPProjectChild).where(ERPProjectChild.project_push_id == project_id)
                          .order_by(ERPProjectChild.position)).all()
    result, failures = [], []
    for child in children:
        job = db.scalar(select(ERPJob).where(ERPJob.idempotency_key == child.idempotency_key))
        error = child.last_error
        if error is None and job is not None and job.status in ('failed', 'superseded'):
            error = job.last_error or f'Job {job.status}'
        if job is None and error is None:
            error = 'Mock job has not been created'
        item = {'record_type': child.record_type, 'external_id': child.external_id,
                'job': job_view(job) if job is not None else None, 'error': error}
        result.append(item)
        if error:
            failures.append({'record_type': child.record_type, 'external_id': child.external_id, 'error': error})
    if failures:
        status = 'partial_failure' if any(item['job'] is not None for item in result) else 'failed'
    elif any(item['job']['status'] in ('queued', 'processing') for item in result):
        status = 'pending'
    else:
        status = 'succeeded'
    return {'mock': True, 'idempotency_key': idempotency_key, 'replayed': replayed, 'status': status,
            'sales_order': result[0], 'work_orders': result[1:], 'blockers': json.loads(row.blockers_json),
            'partial_failures': failures}
