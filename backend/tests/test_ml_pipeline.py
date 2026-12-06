"""End-to-end synthetic holdout checks; never asserts made-up model quality."""
import math
import json
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, Plant, Item, BomLine, Inventory, DemandPoint
from app.db.enterprise_models import WorkCenter, TelemetryLog
from app.db import get_db
from app.ml import registry
from app.ml.trainer import train
from app.api.v1.routes.ml_enterprise import router
from datetime import date, timedelta

@pytest.fixture(scope='module')
def trained(tmp_path_factory):
    registry.ROOT = tmp_path_factory.mktemp('enterprise_models')
    metrics = train()
    return metrics

@pytest.fixture()
def client(trained):
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session=sessionmaker(bind=engine)
    with Session() as db:
        plant=Plant(code='GN-ECOTECH-12',name='Plant',city='Noida')
        product=Item(sku_code='CHAIR',name='Chair',category='Furniture',line='Seating',item_type='finished',uom='ea',standard_cost=1)
        raw=Item(sku_code='WOOD',name='Wood',category='Material',line='Stock',item_type='raw',uom='kg',standard_cost=1)
        db.add_all([plant,product,raw]); db.flush()
        db.add_all([BomLine(parent_item_id=product.id,component_item_id=raw.id,qty_per=2),Inventory(item_id=raw.id,plant_id=plant.id,on_hand=20,allocated=5)])
        for i in range(8): db.add(DemandPoint(sku_code='CHAIR',week_start=date(2026,1,1)+timedelta(weeks=i),quantity=40+i))
        db.commit()
    app=FastAPI();app.include_router(router)
    def override():
        with Session() as db: yield db
    app.dependency_overrides[get_db]=override
    with TestClient(app) as c: yield c
    engine.dispose()

def test_saved_metrics_and_artifacts(trained):
    path=registry.current_dir()
    for name in ('forecast.keras','risk.keras','telemetry.keras','preprocessing.joblib','metrics.json'): assert (path/name).is_file()
    assert json.loads((path/'metrics.json').read_text())['model_version']==trained['model_version']
    def finite(x):
        if isinstance(x,dict): return all(finite(v) for v in x.values())
        if isinstance(x,list): return all(finite(v) for v in x)
        return not isinstance(x,float) or math.isfinite(x)
    assert finite(trained)
    assert 'synthetic' in trained['data_source']
    assert 0 <= trained['forecast']['coverage_p10_p90'] <= 1
    assert 0 <= trained['risk']['roc_auc'] <= 1

def test_forecast_quantiles_and_rollup(client):
    for horizon in (4,12):
        r=client.post('/ml/enterprise-forecast',json={'sku_code':'CHAIR','plant_code':'GN-ECOTECH-12','horizon_weeks':horizon})
        assert r.status_code==200, r.text
        v=r.json(); assert len(v['weekly'])==horizon
        assert all(0<=w['p10']<=w['p50']<=w['p90'] for w in v['weekly'])
        material=v['materials'][0]; assert material['sku_code']=='WOOD'
        assert material['required_p90']==pytest.approx(2*sum(w['p90'] for w in v['weekly']))
        assert material['available']==15
        assert material['reorder_quantity']==pytest.approx(max(0,material['required_p90']-15))
        assert 'not the P90' in v['rollup_note']
    assert client.post('/ml/enterprise-forecast',json={'sku_code':'CHAIR','plant_code':'GN-ECOTECH-12','horizon_weeks':5}).status_code==422

def test_risk_integrated_gradients_are_logit_contributions(client):
    req={'quantity':80,'bom_depth':3,'component_count':18,'lead_time_days':12,'customization':.7,'shipping_mode':'Road LTL','plant_code':'OTHER'}
    r=client.post('/ml/enterprise-risk',json=req); assert r.status_code==200,r.text
    d=r.json(); e=d['explanation']; assert 0<=d['delay_probability']<=1 and d['expected_delay_days']>=0
    assert e['target']=='logit' and len(e['attributions'])==7
    assert 'artificial' in e['baseline_description']
    assert not any('percent' in key for a in e['attributions'] for key in a)
    delta=e['prediction_logit']-e['baseline_logit']; contributions=sum(a['attribution'] for a in e['attributions'])
    assert delta-contributions==pytest.approx(e['completeness_error'],abs=1e-5)
    assert abs(e['completeness_error'])<.03
    assert d['delay_probability']==pytest.approx(1/(1+math.exp(-e['prediction_logit'])),abs=1e-5)

def test_telemetry_is_honest_and_fault_changes_inputs(client):
    req={'temperature':65,'vibration':2,'power':100,'utilization':.65}
    a=client.post('/ml/telemetry/analyze',json=req); b=client.post('/ml/telemetry/inject',json={**req,'fault':'bearing'})
    assert a.status_code==b.status_code==200
    a,b=a.json(),b.json(); assert a['simulated'] is False and b['simulated'] is True
    assert b['input_values']==req and b['analyzed_values']['vibration']==4
    assert 0<=a['capacity_factor']<=1 and 0<=b['capacity_factor']<=1
    assert b['reconstruction_error']!=a['reconstruction_error']
    assert 'not measured' in b['capacity_factor_basis']
    assert not a['persisted'] and not b['persisted']
    assert client.post('/ml/telemetry/analyze',json={**req,'utilization':2}).status_code==422

def test_openapi_and_missing_artifacts(client,monkeypatch,tmp_path):
    schema=client.get('/openapi.json').json()
    assert 'TelemetryResponse' in schema['components']['schemas']
    assert client.get('/ml/metrics').status_code==200
    monkeypatch.setattr(registry,'ROOT',tmp_path)
    assert client.get('/ml/metrics').status_code==503

def test_persistent_telemetry_uses_factory_contract(client):
    from app.db.enterprise_models import WorkCenter, TelemetryLog
    from sqlalchemy import select
    session_override=client.app.dependency_overrides[get_db]
    with next(session_override()) as db:
        plant=db.scalar(select(Plant).where(Plant.code=='GN-ECOTECH-12'))
        db.add(WorkCenter(plant_id=plant.id,code='CUT',name='Cutting',capacity_hours_per_day=8)); db.commit()
    data={'temperature':65,'vibration':2,'power':100,'utilization':.65,'fault':'bearing','work_center_code':'CUT'}
    r=client.post('/ml/telemetry/inject',json=data); assert r.status_code==200,r.text
    output=r.json(); assert output['persisted'] and output['simulated']
    with next(session_override()) as db:
        entry=db.scalar(select(TelemetryLog))
        assert entry.capacity_factor==pytest.approx(output['capacity_factor'])
        assert entry.raw_values_json['input_values']['vibration']==2
        assert entry.raw_values_json['analyzed_values']['vibration']==4
        assert entry.model_version==output['model_version'] and entry.is_simulated
        assert entry.threshold==pytest.approx(output['threshold'])
        from app.services.mrp_engine import telemetry_for
        center=db.scalar(select(WorkCenter).where(WorkCenter.code=='CUT'))
        scheduler=telemetry_for(db,center,entry.observed_at.date())
        assert scheduler['capacity_factor']==pytest.approx(output['capacity_factor'])
        assert scheduler['telemetry']['is_simulated'] is True
        stale=telemetry_for(db,center,entry.observed_at.date()+timedelta(days=3))
        assert stale['telemetry_status']=='stale' and stale['capacity_factor']==1.0
    assert client.post('/ml/telemetry/analyze',json={'temperature':65,'vibration':2,'power':100,'utilization':.65,'work_center_code':'UNKNOWN'}).status_code==404
