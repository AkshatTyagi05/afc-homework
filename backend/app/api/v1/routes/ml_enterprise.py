"""Opt-in enterprise endpoints. Synthetic training is not operational validation."""
from datetime import datetime, timezone
from typing import Literal
import math
import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db import get_db
from app.db.models import DemandPoint, Inventory
from app.services.bom_engine import get_item, get_plant, leaf_requirements
from app.ml import registry
from app.ml.explain import integrated_gradients

router = APIRouter(prefix='/ml', tags=['Enterprise ML (synthetic demo)'])

class StrictModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')

class ForecastRequest(StrictModel):
    sku_code: str = Field(min_length=1, max_length=64)
    plant_code: str = Field(min_length=1, max_length=32)
    horizon_weeks: Literal[4, 12] = 4

class QuantileWeek(StrictModel):
    week: int
    p10: float
    p50: float
    p90: float

class MaterialRequirement(StrictModel):
    sku_code: str
    name: str
    uom: str
    qty_per_unit: float
    required_p50: float
    required_p90: float
    available: float
    reorder_quantity: float
    reorder: bool

class ForecastResponse(StrictModel):
    sku_code: str
    plant_code: str
    horizon_weeks: Literal[4, 12]
    weekly: list[QuantileWeek]
    materials: list[MaterialRequirement]
    data_source: str
    model_version: str
    rollup_note: str

class RiskRequest(StrictModel):
    quantity: float = Field(ge=0, le=100000)
    bom_depth: float = Field(ge=0, le=100)
    component_count: float = Field(ge=0, le=10000)
    lead_time_days: float = Field(ge=0, le=10000)
    customization: float = Field(ge=0, le=1)
    shipping_mode: Literal['Road LTL', 'Dedicated truck', 'Installation crew']
    plant_code: Literal['GN-ECOTECH-12', 'OTHER']

class Attribution(StrictModel):
    feature: str
    attribution: float

class RiskExplanation(StrictModel):
    target: Literal['logit']
    baseline_logit: float
    prediction_logit: float
    attributions: list[Attribution]
    completeness_error: float
    baseline_description: str

class RiskResponse(StrictModel):
    delay_probability: float = Field(ge=0,le=1)
    expected_delay_days: float = Field(ge=0)
    explanation: RiskExplanation
    data_source: str
    model_version: str

class TelemetryRequest(StrictModel):
    temperature: float = Field(ge=-100, le=1000)
    vibration: float = Field(ge=0, le=1000)
    power: float = Field(ge=0, le=100000)
    utilization: float = Field(ge=0, le=1)
    work_center_code: str | None = Field(default=None,min_length=1,max_length=64)

class FaultRequest(TelemetryRequest):
    fault: Literal['bearing', 'overheat', 'overload']

class TelemetryResponse(StrictModel):
    reconstruction_error: float = Field(ge=0)
    threshold: float = Field(gt=0)
    is_anomaly: bool
    capacity_factor: float = Field(ge=0,le=1)
    capacity_factor_basis: str
    data_source: str
    model_version: str
    simulated: bool
    fault: Literal['bearing', 'overheat', 'overload'] | None = None
    observed_at: datetime
    work_center_code: str | None
    persisted: bool
    input_values: dict[str,float]
    analyzed_values: dict[str,float]

class RegressionMetrics(StrictModel):
    mae: float
    rmse: float

class ForecastMetrics(RegressionMetrics):
    coverage_p10_p90: float
    test_samples: int
    note: str

class RiskMetrics(StrictModel):
    roc_auc: float
    precision: float
    recall: float
    confusion_matrix: list[list[int]]
    confusion_matrix_order: list[str]
    delay_days: RegressionMetrics
    test_samples: int

class TelemetryMetrics(StrictModel):
    threshold: float
    threshold_basis: str
    roc_auc: float
    precision: float
    recall: float
    confusion_matrix: list[list[int]]
    confusion_matrix_order: list[str]
    test_samples: int

class MetricsResponse(StrictModel):
    model_version: str
    data_source: str
    seed: int
    validation: str
    forecast: ForecastMetrics
    risk: RiskMetrics
    telemetry: TelemetryMetrics
    training_seconds: float

def bundle():
    try: return registry.load_bundle()
    except registry.ModelsUnavailable as exc: raise HTTPException(503, str(exc)) from exc

@router.get('/metrics', response_model=MetricsResponse)
def metrics():
    return bundle()[2]

@router.post('/enterprise-forecast', response_model=ForecastResponse)
def forecast(req: ForecastRequest, db: Session = Depends(get_db)):
    models, prep, meta = bundle()
    item, plant = get_item(db, req.sku_code), get_plant(db, req.plant_code)
    if item.item_type != 'finished': raise HTTPException(422, 'Forecast BOM rollup requires a finished SKU')
    history = db.scalars(select(DemandPoint).where(DemandPoint.sku_code==req.sku_code).order_by(DemandPoint.week_start.desc()).limit(8)).all()
    if len(history)<8: raise HTTPException(422, 'At least eight demand history observations are required')
    x = np.asarray([p.quantity for p in reversed(history)],dtype='float32').reshape(1,8,1)/prep['forecast_scale']
    pred = np.maximum(0, np.sort(models['forecast'](x, training=False).numpy()[0], axis=-1))*prep['forecast_scale']
    weekly = [{'week':i+1,'p10':float(v[0]),'p50':float(v[1]),'p90':float(v[2])} for i,v in enumerate(pred[:req.horizon_weeks])]
    materials=[]
    for mat, qty in leaf_requirements(db,item):
        inv=db.scalar(select(Inventory).where(Inventory.item_id==mat.id,Inventory.plant_id==plant.id))
        available=max(0.,float(inv.on_hand-inv.allocated)) if inv else 0.
        p50=sum(v['p50'] for v in weekly)*qty; p90=sum(v['p90'] for v in weekly)*qty
        reorder=max(0.,p90-available)
        materials.append({'sku_code':mat.sku_code,'name':mat.name,'uom':mat.uom,'qty_per_unit':float(qty),'required_p50':p50,'required_p90':p90,'available':available,'reorder_quantity':reorder,'reorder':reorder>0})
    return {'sku_code':req.sku_code,'plant_code':req.plant_code,'horizon_weeks':req.horizon_weeks,'weekly':weekly,'materials':materials,'data_source':meta['data_source'],'model_version':meta['model_version'],'rollup_note':'Sum of weekly marginal P90s is a planning heuristic, not the P90 of cumulative demand; reorder excludes lead times and inbound inventory.'}

@router.post('/enterprise-risk',response_model=RiskResponse)
def risk(req: RiskRequest):
    models, prep, meta = bundle()
    raw=np.asarray([[req.quantity,req.bom_depth,req.component_count,req.lead_time_days,req.customization]],dtype='float32')
    x=prep['risk_scaler'].transform(raw).astype('float32'); mode=prep['modes'].index(req.shipping_mode); plant=prep['plants'].index(req.plant_code)
    out=models['risk']([x,np.asarray([[mode]],'int32'),np.asarray([[plant]],'int32')],training=False).numpy()[0]
    logit=float(out[0]); probability=1/(1+math.exp(-max(-60,min(60,logit))))
    explanation=integrated_gradients(models['risk'],x[0],mode,plant)
    return {'delay_probability':probability,'expected_delay_days':max(0.,float(out[1])),'explanation':explanation,'data_source':meta['data_source'],'model_version':meta['model_version']}

def _persist(db, req, result):
    # Implemented against the factory team's optional model, without editing it.
    if not req.work_center_code: return False
    try:
        from app.db.enterprise_models import WorkCenter, TelemetryLog
    except ImportError as exc:
        raise HTTPException(503,'Factory telemetry storage is not installed') from exc
    centers=db.scalars(select(WorkCenter).where(WorkCenter.code==req.work_center_code)).all()
    if not centers: raise HTTPException(404,'Unknown work center')
    if len(centers)>1: raise HTTPException(409,'Work center code is ambiguous across plants')
    row=TelemetryLog(work_center_id=centers[0].id,observed_at=result['observed_at'].replace(tzinfo=None),anomaly=result['is_anomaly'],capacity_factor=result['capacity_factor'],source='tensorflow_reconstruction_error_heuristic',is_simulated=result['simulated'],model_version=result['model_version'],raw_values_json={'input_values':result['input_values'],'analyzed_values':result['analyzed_values'],'fault':result['fault']},reconstruction_error=result['reconstruction_error'],threshold=result['threshold'])
    db.add(row); db.commit()
    return True

def analyze(req, fault, db):
    models, prep, meta = bundle()
    inputs={k:float(getattr(req,k)) for k in ('temperature','vibration','power','utilization')}
    values=inputs.copy()
    if fault=='bearing': values['vibration']+=2.0
    elif fault=='overheat': values['temperature']+=20.0
    elif fault=='overload': values['power']+=40.0; values['utilization']=min(1.,values['utilization']+.25)
    x=prep['telemetry_scaler'].transform(np.asarray([list(values.values())],dtype='float32')).astype('float32')
    reconstructed=models['telemetry'](x,training=False).numpy()
    error=float(np.mean((reconstructed-x)**2)); threshold=float(prep['telemetry_threshold'])
    # This is a monotonic planning proxy, not a measured capacity or a trained capacity model.
    factor=float(min(1., threshold/max(error,1e-12)))
    result={'reconstruction_error':error,'threshold':threshold,'is_anomaly':error>threshold,'capacity_factor':factor,'capacity_factor_basis':'Heuristic min(1, threshold / reconstruction_error); not measured capacity or a trained capacity prediction.', 'data_source':meta['data_source'],'model_version':meta['model_version'],'simulated':fault is not None,'fault':fault,'observed_at':datetime.now(timezone.utc),'work_center_code':req.work_center_code,'persisted':False,'input_values':inputs,'analyzed_values':values}
    result['persisted']=_persist(db,req,result)
    return result

@router.post('/telemetry/analyze',response_model=TelemetryResponse)
def telemetry(req:TelemetryRequest,db:Session=Depends(get_db)):
    return analyze(req,None,db)

@router.post('/telemetry/inject',response_model=TelemetryResponse)
def inject(req:FaultRequest,db:Session=Depends(get_db)):
    return analyze(req,req.fault,db)
