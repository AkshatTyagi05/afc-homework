"""Windowed TensorFlow forecast. API: forecast(db, sku_code, horizon_weeks, include_components)."""
from __future__ import annotations
import json
import math
from datetime import timedelta
from functools import lru_cache
import numpy as np
from sqlalchemy import select
from app.config import settings
from app.db.models import DataSource, DemandPoint
from app.errors import ApiError
from app.ml.features import WINDOW
from app.ml.runtime import MODEL_LOCK, tf
from app.services.bom_engine import get_item, leaf_requirements


def train(db, epochs=45):
    rows=db.scalars(select(DemandPoint).order_by(DemandPoint.sku_code,DemandPoint.week_start)).all()
    by_sku={}
    for row in rows: by_sku.setdefault(row.sku_code,[]).append(float(row.quantity))
    x_train=[]; y_train=[]; x_test=[]; y_test=[]; test_scales=[]; scales={}
    for sku,series in by_sku.items():
        if len(series)<WINDOW+6: continue
        split=max(WINDOW+1,int(len(series)*0.8))
        scale=max(1.,float(np.mean(series[:split])))
        scales[sku]=scale
        for i in range(WINDOW,len(series)):
            window=np.array(series[i-WINDOW:i],dtype=np.float32)/scale
            if i<split: x_train.append(window); y_train.append(series[i]/scale)
            else: x_test.append(window); y_test.append(series[i]); test_scales.append(scale)
    if not x_train or not x_test: raise ValueError('Not enough demand history to train: seed at least 14 weeks per SKU.')
    tf.keras.utils.set_random_seed(42)
    model=tf.keras.Sequential([tf.keras.layers.Input((WINDOW,)),tf.keras.layers.Dense(32,activation='relu'),tf.keras.layers.Dense(16,activation='relu'),tf.keras.layers.Dense(1)])
    model.compile(optimizer=tf.keras.optimizers.Adam(0.005),loss='mse')
    x=np.asarray(x_train,dtype=np.float32); y=np.asarray(y_train,dtype=np.float32)
    rng=np.random.default_rng(42)
    # Explicit batches avoid tf.data's private thread pools on constrained CPUs.
    for _ in range(epochs):
        for indices in np.array_split(rng.permutation(len(x)), max(1, math.ceil(len(x)/64))): model.train_on_batch(x[indices],y[indices])
    pred=np.asarray(model(np.asarray(x_test,dtype=np.float32),training=False)).reshape(-1)*np.asarray(test_scales)
    err=pred-np.asarray(y_test)
    metrics={'mae':round(float(np.mean(np.abs(err))),4),'rmse':round(float(np.sqrt(np.mean(err**2))),4),'test_windows':len(y_test),'train_windows':len(y_train),'split':'chronological per SKU, last 20% held out','units':'items per week'}
    meta={'window':WINDOW,'scales':scales,'metrics':metrics,'training_note':'Demo forecast; Superstore category proxies and/or synthetic data, not AFC actuals.'}
    settings.demand_model_path.parent.mkdir(parents=True,exist_ok=True)
    tmp=settings.demand_model_path.with_name(settings.demand_model_path.stem+'.tmp.keras')
    model.save(tmp); tmp.replace(settings.demand_model_path)
    settings.demand_meta_path.write_text(json.dumps(meta,indent=2))
    _load.cache_clear()
    return metrics


@lru_cache(maxsize=1)
def _load():
    if not settings.demand_model_path.exists() or not settings.demand_meta_path.exists():
        raise ApiError(503,'model_not_trained','Demand model missing. Run backend/train_models.py.')
    return tf.keras.models.load_model(settings.demand_model_path,compile=False),json.loads(settings.demand_meta_path.read_text())


def forecast(db, sku_code: str, horizon_weeks: int, include_components: bool) -> dict:
    item=get_item(db,sku_code)
    if item.item_type!='finished': raise ApiError(422,'not_a_finished_sku','Forecast expects a finished AFC SKU.',{'sku_code':sku_code})
    if not 1<=horizon_weeks<=16: raise ApiError(422,'invalid_horizon','Horizon must be between 1 and 16 weeks.')
    rows=db.scalars(select(DemandPoint).where(DemandPoint.sku_code==sku_code).order_by(DemandPoint.week_start)).all()
    if len(rows)<WINDOW: raise ApiError(422,'insufficient_history',f'At least {WINDOW} weeks of history are needed.',{'sku_code':sku_code})
    with MODEL_LOCK:
        model,meta=_load()
        scale=max(1.,float(meta.get('scales',{}).get(sku_code,np.mean([r.quantity for r in rows]))))
        window=[float(r.quantity)/scale for r in rows[-WINDOW:]]
        future=[]
        for i in range(horizon_weeks):
            val=max(0.,float(model(np.array([window],dtype=np.float32),training=False).numpy()[0,0])*scale)
            future.append({'week_start':rows[-1].week_start+timedelta(weeks=i+1),'quantity':round(val,2),'source':'forecast'})
            window=window[1:]+[val/scale]
    total=sum(p['quantity'] for p in future)
    components=[{'sku_code':c.sku_code,'name':c.name,'uom':c.uom,'qty_per_parent':qty,'total_forecast_qty':round(qty*total,2)} for c,qty in leaf_requirements(db,item)] if include_components else []
    source=db.scalar(select(DataSource).where(DataSource.name=='AFC demo demand'))
    return {'sku_code':sku_code,'sku_name':item.name,'horizon_weeks':horizon_weeks,'metrics':meta['metrics'],
            'series':[{'week_start':r.week_start,'quantity':float(r.quantity),'source':'history'} for r in rows]+future,
            'components':components,'data_note':(source.note if source else meta.get('training_note','Demo data; not AFC actuals.'))}
