"""Contract, persistence and security tests for the local-only ERP mock."""
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.db.erp_models import ERPEvent, ERPJob, ERPRecord, utcnow
from app.api.v1.routes.enterprise_erp import router
from app.services import enterprise_erp as service


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("NETSUITE_WEBHOOK_SECRET", raising=False)
    engine = create_engine(f"sqlite:///{tmp_path / 'erp.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    def override():
        with Session() as db:
            yield db
    app.dependency_overrides[get_db] = override
    with TestClient(app, client=("127.0.0.1", 1234)) as client:
        yield client, Session
    engine.dispose()


def push_body(key="key-1", failures=0, record_type="workOrder", external_id="WO-1", payload=None):
    return {"idempotency_key": key, "record_type": record_type, "external_id": external_id,
            "payload": payload if payload is not None else {"externalId": external_id,
              "operationTask": {"items": [{"sequence": 10, "status": "pending"}]},
              "wip": {"issued": 0, "completed": 0}}, "simulate_failures": failures}


def signed(body, secret="test-secret"):
    raw = json.dumps(body, separators=(",", ":")).encode()
    return raw, hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def webhook_body(event="evt-1", payload=None):
    return {"event_id": event, "record_type": "workOrder", "external_id": "WO-1",
            "payload": payload if payload is not None else {"status": "released"}}


def make_due(Session, job_id):
    with Session.begin() as db:
        job = db.get(ERPJob, job_id)
        job.next_attempt_at = utcnow() - timedelta(seconds=1)


def test_lifecycle_types_state_and_idempotency(setup):
    client, Session = setup
    examples = {
        "estimate": {"entity": {"id": "C-1"}, "item": {"items": [{"quantity": 2}]}},
        "salesOrder": {"createdFrom": {"id": "E-1"}, "item": {"items": []}},
        "bom": {"assemblyItem": {"id": "SKU-1"}},
        "bomRevision": {"billOfMaterials": {"id": "BOM-1"}, "component": {"items": []}},
        "workOrder": {"operationTask": {"items": [{"sequence": 10, "status": "open"}]}, "wip": {"issued": 2, "completed": 1}},
        "purchaseOrder": {"entity": {"id": "V-1"}, "item": {"items": []}},
        "itemFulfillment": {"createdFrom": {"id": "SO-1"}, "shipping": {"eWayBill": "illustrative", "lrNumber": "illustrative"}},
    }
    for index, (typ, payload) in enumerate(examples.items()):
        body = push_body(f"key-{index}", record_type=typ, external_id=f"id-{index}", payload=payload)
        response = client.post('/api/v1/enterprise/erp/push', json=body)
        assert response.status_code == 200
        assert response.json()['job']['status'] == 'succeeded'
        assert response.json()['replayed'] is False
        replay = client.post('/api/v1/enterprise/erp/push', json=body).json()
        assert replay['replayed'] is True and replay['job']['id'] == response.json()['job']['id']
        body['payload'] = {'changed': True}
        assert client.post('/api/v1/enterprise/erp/push', json=body).status_code == 409
    state = client.get('/api/v1/enterprise/erp/state').json()
    assert len(state['local']) == len(state['remote']) == 7
    assert len(state['events']) == 14
    assert client.get('/api/v1/enterprise/erp/drift').json() == {'drift': []}
    with Session() as db:
        assert len(db.scalars(select(ERPJob)).all()) == 7
        assert len(db.scalars(select(ERPRecord)).all()) == 14


def test_due_worker_and_retry_backoff_are_bounded_and_replay_safe(setup):
    client, Session = setup
    body = push_body(failures=2)
    job = client.post('/api/v1/enterprise/erp/push', json=body).json()['job']
    assert (job['status'], job['attempts']) == ('queued', 1)
    assert job['next_attempt_at'].endswith('Z')
    assert client.post(f"/api/v1/enterprise/erp/jobs/{job['id']}/retry").status_code == 409
    assert client.post('/api/v1/enterprise/erp/jobs/process-due').json()['count'] == 0
    assert client.post('/api/v1/enterprise/erp/push', json=body).json()['job']['attempts'] == 1
    make_due(Session, job['id'])
    result = client.post('/api/v1/enterprise/erp/jobs/process-due').json()
    assert result['count'] == 1 and result['processed'][0]['attempts'] == 2
    assert client.post('/api/v1/enterprise/erp/jobs/process-due').json()['count'] == 0
    with Session() as db:
        queued = db.get(ERPJob, job['id'])
        delay = (queued.next_attempt_at - queued.updated_at).total_seconds()
        # onupdate may timestamp the flush a few milliseconds after scheduling
        assert 9.5 <= delay <= 10
    make_due(Session, job['id'])
    result = client.post(f"/api/v1/enterprise/erp/jobs/{job['id']}/retry").json()['job']
    assert result['status'] == 'succeeded' and result['attempts'] == 3
    assert client.post(f"/api/v1/enterprise/erp/jobs/{job['id']}/retry").status_code == 409
    assert client.post('/api/v1/enterprise/erp/jobs/99999/retry').status_code == 404


def test_exhaustion_and_superseded_queue(setup):
    client, Session = setup
    job = client.post('/api/v1/enterprise/erp/push', json=push_body(failures=4)).json()['job']
    with Session.begin() as db:
        db.get(ERPJob, job['id']).simulate_failures = 10
    for i in range(2, 6):
        make_due(Session, job['id'])
        out = client.post(f"/api/v1/enterprise/erp/jobs/{job['id']}/retry").json()['job']
        assert out['attempts'] == i
    assert out['status'] == 'failed' and out['next_attempt_at'] is None
    old = client.post('/api/v1/enterprise/erp/push', json=push_body('old', failures=1)).json()['job']
    new = client.post('/api/v1/enterprise/erp/push', json=push_body('new', payload={'version': 2})).json()['job']
    assert new['status'] == 'succeeded'
    make_due(Session, old['id'])
    assert client.post(f"/api/v1/enterprise/erp/jobs/{old['id']}/retry").json()['job']['status'] == 'superseded'
    assert client.get('/api/v1/enterprise/erp/state').json()['remote'][0]['payload'] == {'version': 2}


def test_webhook_rejects_missing_secret_and_bad_signatures_and_dedupes(setup, monkeypatch):
    client, Session = setup
    body = webhook_body()
    raw, signature = signed(body)
    path = '/api/v1/webhooks/netsuite'
    assert client.post(path, content=raw, headers={'X-NetSuite-Signature': signature}).status_code == 503
    assert client.post('/api/v1/enterprise/erp/webhook-simulate', json=body).status_code == 503
    monkeypatch.setenv('NETSUITE_WEBHOOK_SECRET', 'test-secret')
    assert client.post(path, content=raw).status_code == 401
    assert client.post(path, content=raw, headers={'X-NetSuite-Signature': '0' * 64}).status_code == 401
    assert client.post(path, content=raw + b' ', headers={'X-NetSuite-Signature': signature}).status_code == 401
    response = client.post(path, content=raw, headers={'X-NetSuite-Signature': 'sha256=' + signature})
    assert response.json() == {'event_id': 'evt-1', 'duplicate': False, 'applied': True}
    assert client.post(path, content=raw, headers={'X-NetSuite-Signature': signature}).json()['duplicate'] is True
    changed_raw, changed_signature = signed(webhook_body(payload={'status': 'changed'}))
    assert client.post(path, content=changed_raw, headers={'X-NetSuite-Signature': changed_signature}).status_code == 409
    simulated = client.post('/api/v1/enterprise/erp/webhook-simulate', json=webhook_body('evt-2'))
    assert simulated.json() == {'event_id': 'evt-2', 'duplicate': False, 'applied': True}
    assert client.post('/api/v1/enterprise/erp/webhook-simulate', json=webhook_body('evt-2')).json()['duplicate'] is True
    assert 'test-secret' not in response.text + simulated.text + client.get('/api/v1/enterprise/erp/state').text
    with Session() as db:
        assert len(db.scalars(select(ERPEvent).where(ERPEvent.event_type == 'webhook_received')).all()) == 2


def test_simulator_non_loopback_forbidden(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setenv('NETSUITE_WEBHOOK_SECRET', 'test-secret')
    with TestClient(client.app, client=('192.0.2.10', 100)) as remote:
        assert remote.post('/api/v1/enterprise/erp/webhook-simulate', json=webhook_body()).status_code == 403


def test_drift_resolution_is_explicit_and_persistent(setup, monkeypatch):
    client, Session = setup
    client.post('/api/v1/enterprise/erp/push', json=push_body())
    monkeypatch.setenv('NETSUITE_WEBHOOK_SECRET', 'test-secret')
    assert client.post('/api/v1/enterprise/erp/webhook-simulate', json=webhook_body()).status_code == 200
    rows = client.get('/api/v1/enterprise/erp/drift').json()['drift']
    assert len(rows) == 1 and rows[0]['remote'] == {'status': 'released'}
    req = {'record_type': 'workOrder', 'external_id': 'WO-1', 'direction': 'remote_to_local'}
    assert client.post('/api/v1/enterprise/erp/drift/resolve', json=req).json()['resolved'] == req
    assert client.get('/api/v1/enterprise/erp/drift').json() == {'drift': []}
    assert client.get('/api/v1/enterprise/erp/state').json()['local'][0]['payload'] == {'status': 'released'}
    assert client.post('/api/v1/enterprise/erp/drift/resolve', json={**req, 'external_id': 'missing'}).status_code == 404
    with Session() as db:
        assert db.scalar(select(ERPEvent).where(ERPEvent.event_type == 'drift_resolved')) is not None


def test_push_transaction_rolls_back_when_local_write_fails(setup, monkeypatch):
    _, Session = setup
    def fail(*args, **kwargs):
        raise RuntimeError('simulated write failure')
    with Session() as db:
        monkeypatch.setattr(service, 'put_record', fail)
        with pytest.raises(RuntimeError):
            service.push(db, push_body())
        db.rollback()
    with Session() as db:
        assert db.scalars(select(ERPJob)).all() == []
        assert db.scalars(select(ERPEvent)).all() == []


def test_worker_write_failure_rolls_back_claim_and_attempt(setup, monkeypatch):
    client, Session = setup
    job = client.post('/api/v1/enterprise/erp/push', json=push_body(failures=1)).json()['job']
    make_due(Session, job['id'])
    with Session.begin() as db:
        db.get(ERPJob, job['id']).simulate_failures = 0
    def fail(*args, **kwargs):
        raise RuntimeError('simulated failure during remote write')
    with Session() as db:
        monkeypatch.setattr(service, 'put_record', fail)
        with pytest.raises(RuntimeError):
            service.process_job(db, job['id'])
        db.rollback()
    with Session() as db:
        row = db.get(ERPJob, job['id'])
        assert row.status == 'queued' and row.attempts == 1
        assert db.scalar(select(ERPRecord).where(ERPRecord.side == 'remote')) is None


def test_concurrent_duplicate_push_has_one_durable_job(setup):
    from concurrent.futures import ThreadPoolExecutor
    _, Session = setup
    body = push_body()
    def send():
        with Session() as db:
            job, replayed = service.push(db, body)
            return job.id, replayed
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(), range(2)))
    assert results[0][0] == results[1][0]
    assert sorted(replayed for _, replayed in results) == [False, True]
    with Session() as db:
        assert len(db.scalars(select(ERPJob)).all()) == 1
        assert len(db.scalars(select(ERPEvent).where(ERPEvent.event_type == 'attempt_succeeded')).all()) == 1


def seed_project(Session):
    from app.db.models import BomLine, Item, Plant
    from app.db.enterprise_models import RoutingStep, WorkCenter
    with Session.begin() as db:
        plant = Plant(code='TEST-PLANT', name='Demo', city='Noida')
        root = Item(sku_code='FIN', name='Finished', category='test', line='test', item_type='finished', uom='ea', standard_cost=1)
        component = Item(sku_code='COMP', name='Component', category='test', line='test', item_type='assembly', uom='ea', standard_cost=1)
        db.add_all([plant, root, component]); db.flush()
        center = WorkCenter(plant_id=plant.id, code='CUT', name='Cutting', capacity_hours_per_day=8)
        db.add(center); db.flush()
        db.add_all([BomLine(parent_item_id=root.id, component_item_id=component.id, qty_per=1),
                    RoutingStep(item_id=root.id, work_center_id=center.id, sequence=10, hours_per_unit=1, yield_rate=1),
                    RoutingStep(item_id=component.id, work_center_id=center.id, sequence=20, hours_per_unit=1, yield_rate=1)])
    return {'project_name': 'Example', 'installation_date': '2027-01-20', 'as_of_date': '2027-01-01',
            'zones': [{'name': 'Zone A', 'site_ready': False,
                       'items': [{'sku_code': 'FIN', 'quantity': 2}]}]}


def test_project_push_uses_actual_mrp_snapshot_and_replay(setup):
    from app.services.mrp_engine import simulate_mrp
    from app.db.enterprise_models import WorkCenter
    from app.db.erp_models import ERPProjectPush, ERPProjectChild
    client, Session = setup
    project = seed_project(Session)
    with Session() as db:
        expected = simulate_mrp(db, project)
    body = {'idempotency_key': 'project-A', 'project': project}
    response = client.post('/api/v1/enterprise/erp/push-project', json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['mock'] is True and result['status'] == 'succeeded' and not result['replayed']
    assert result['sales_order']['record_type'] == 'salesOrder'
    assert len(result['work_orders']) == len(expected['operations']) == 2
    assert result['blockers'] == {'alerts': expected['alerts'], 'zones': expected['zones']}
    assert result['blockers']['zones'][0]['dispatch_blocked'] is True
    for item, operation in zip(result['work_orders'], expected['operations']):
        payload = item['job']['payload']
        assert item['job']['status'] == 'succeeded'
        assert payload['assemblyItem']['id'] == operation['sku_code']
        assert payload['quantity'] == operation['quantity']
        assert payload['startDate'] == operation['start_date']
        assert payload['endDate'] == operation['end_date']
        assert payload['operationTask']['items'][0]['dailyHours'] == operation['daily_hours']
    first_ids = [result['sales_order']['job']['id']] + [x['job']['id'] for x in result['work_orders']]
    with Session.begin() as db:
        db.scalar(select(WorkCenter)).capacity_hours_per_day = 0
    replay = client.post('/api/v1/enterprise/erp/push-project', json=body)
    assert replay.status_code == 200 and replay.json()['replayed'] is True
    assert [replay.json()['sales_order']['job']['id']] + [x['job']['id'] for x in replay.json()['work_orders']] == first_ids
    assert replay.json()['blockers'] == result['blockers']  # frozen, no second simulation
    changed = {**project, 'project_name': 'Changed'}
    assert client.post('/api/v1/enterprise/erp/push-project', json={**body, 'project': changed}).status_code == 409
    with Session() as db:
        assert len(db.scalars(select(ERPProjectPush)).all()) == 1
        assert len(db.scalars(select(ERPProjectChild)).all()) == 3
        assert len(db.scalars(select(ERPJob)).all()) == 3
        assert {row.record_type for row in db.scalars(select(ERPRecord)).all()} == {'salesOrder', 'workOrder'}


def test_project_push_rejects_unschedulable_and_invalid_without_writes(setup):
    from app.db.enterprise_models import WorkCenter
    from app.db.erp_models import ERPProjectPush
    client, Session = setup
    project = seed_project(Session)
    with Session.begin() as db:
        db.scalar(select(WorkCenter)).capacity_hours_per_day = 0
    response = client.post('/api/v1/enterprise/erp/push-project', json={'idempotency_key': 'bad', 'project': project})
    assert response.status_code == 422 and 'safely mapped' in response.json()['detail']
    invalid = {**project, 'zones': [{'name': 'A', 'site_ready': True, 'items': [{'sku_code': 'UNKNOWN', 'quantity': 1}]}]}
    assert client.post('/api/v1/enterprise/erp/push-project', json={'idempotency_key': 'bad-2', 'project': invalid}).status_code == 422
    with Session() as db:
        assert db.scalars(select(ERPProjectPush)).all() == []
        assert db.scalars(select(ERPJob)).all() == []
        assert db.scalars(select(ERPRecord)).all() == []


def test_project_partial_failure_replay_resumes_without_duplicate_writes(setup, monkeypatch):
    from app.db.erp_models import ERPProjectChild
    client, Session = setup
    body = {'idempotency_key': 'partial', 'project': seed_project(Session)}
    original = service.push
    failed = {'done': False}
    def failing_once(db, req):
        if req['record_type'] == 'workOrder' and not failed['done']:
            failed['done'] = True
            raise RuntimeError('injected failure; do not expose details')
        return original(db, req)
    monkeypatch.setattr(service, 'push', failing_once)
    response = client.post('/api/v1/enterprise/erp/push-project', json=body)
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == 'partial_failure' and len(result['partial_failures']) == 1
    assert result['sales_order']['job']['status'] == 'succeeded'
    assert result['work_orders'][0]['job'] is None and result['work_orders'][0]['error']
    assert result['work_orders'][1]['job']['status'] == 'succeeded'
    assert 'injected' not in response.text
    with Session() as db:
        assert db.scalar(select(ERPProjectChild).where(ERPProjectChild.last_error.is_not(None))) is not None
        assert len(db.scalars(select(ERPJob)).all()) == 2
    monkeypatch.setattr(service, 'push', original)
    replay = client.post('/api/v1/enterprise/erp/push-project', json=body).json()
    assert replay['replayed'] is True and replay['status'] == 'succeeded' and replay['partial_failures'] == []
    assert replay['sales_order']['job']['id'] == result['sales_order']['job']['id']
    assert replay['work_orders'][1]['job']['id'] == result['work_orders'][1]['job']['id']
    with Session() as db:
        assert len(db.scalars(select(ERPJob)).all()) == 3
        assert db.scalars(select(ERPProjectChild).where(ERPProjectChild.last_error.is_not(None))).all() == []


def test_project_replay_after_job_commit_but_before_attempt(setup, monkeypatch):
    client, Session = setup
    body = {'idempotency_key': 'crash-window', 'project': seed_project(Session)}
    original = service.process_job
    fired = {'done': False}
    def fail_after_enqueue(db, job_id, require_due=True):
        job = db.get(ERPJob, job_id)
        if job.record_type == 'workOrder' and not fired['done']:
            fired['done'] = True
            raise RuntimeError('simulated crash after enqueue')
        return original(db, job_id, require_due)
    monkeypatch.setattr(service, 'process_job', fail_after_enqueue)
    response = client.post('/api/v1/enterprise/erp/push-project', json=body).json()
    assert response['status'] == 'partial_failure'
    affected = response['work_orders'][0]
    assert affected['job']['status'] == 'queued' and affected['job']['attempts'] == 0
    job_id = affected['job']['id']
    monkeypatch.setattr(service, 'process_job', original)
    replay = client.post('/api/v1/enterprise/erp/push-project', json=body).json()
    assert replay['replayed'] and replay['status'] == 'pending'
    assert replay['work_orders'][0]['job']['id'] == job_id
    assert replay['work_orders'][0]['job']['attempts'] == 0
    run = client.post('/api/v1/enterprise/erp/jobs/process-due').json()
    assert run['count'] == 1 and run['processed'][0]['id'] == job_id
    done = client.post('/api/v1/enterprise/erp/push-project', json=body).json()
    assert done['status'] == 'succeeded' and done['work_orders'][0]['job']['id'] == job_id
    with Session() as db:
        assert len(db.scalars(select(ERPJob)).all()) == 3


def test_project_rejects_missing_routing_without_partial_records(setup):
    from app.db.enterprise_models import RoutingStep
    from app.db.erp_models import ERPProjectPush
    client, Session = setup
    project = seed_project(Session)
    with Session.begin() as db:
        root_step = db.scalar(select(RoutingStep).where(RoutingStep.sequence == 10))
        db.delete(root_step)
    result = client.post('/api/v1/enterprise/erp/push-project', json={'idempotency_key': 'missing-route', 'project': project})
    assert result.status_code == 422 and 'missing routing' in result.json()['detail']
    with Session() as db:
        assert db.scalars(select(ERPProjectPush)).all() == []
        assert db.scalars(select(ERPJob)).all() == []


def test_project_push_via_mounted_application(setup):
    # Exercise main's mounted router with isolated SQLite; do not run its
    # lifespan, which would otherwise create tables on the production engine.
    from app.main import app
    standalone, Session = setup
    project = seed_project(Session)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = standalone.app.dependency_overrides[get_db]
    actual = TestClient(app, client=('127.0.0.1', 4242))
    try:
        result = actual.post('/api/v1/enterprise/erp/push-project',
                             json={'idempotency_key': 'integrated', 'project': project})
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'succeeded'
        assert len(result.json()['work_orders']) == 2
    finally:
        actual.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
