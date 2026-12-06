"""TensorFlow delay classifier. API: predict(db, request: DelayRequest) -> dict."""
from __future__ import annotations
import json
import math
from functools import lru_cache
import numpy as np
from app.config import settings
from app.errors import ApiError
from app.ml.datasets import dataco_records
from app.ml.features import FEATURE_NAMES, SHIPPING_MODES, delay_feature_vector
from app.ml.runtime import MODEL_LOCK, tf
from app.schemas import DelayRequest
from app.services.bom_engine import complexity, get_item, get_plant


def _examples():
    records,sources=dataco_records()
    if len(records)>=100 and len({r[-1] for r in records})==2:
        return records, 'DataCo proxy', [f'{p.name}: {count} accepted rows' for p,count in sources]
    rng=np.random.default_rng(31415); records=[]
    for _ in range(2400):
        qty=int(rng.integers(1,201)); depth=int(rng.integers(1,5)); count=int(rng.integers(3,26)); lead=int(rng.integers(2,46)); custom=float(rng.uniform(0,1)); mode=SHIPPING_MODES[int(rng.integers(0,3))]; plant=('GN-ECOTECH-12','GN-ECOTECH-II')[int(rng.integers(0,2))]
        logit=-0.65+qty/100+depth*0.28+count*0.035-lead*0.095+custom*1.35+(0.4 if mode=='Road LTL' else -0.15)+(0.1 if plant=='GN-ECOTECH-12' else 0)
        probability=1/(1+math.exp(-logit)); label=int(rng.random()<probability)
        records.append((qty,depth,count,lead,custom,mode,plant,label))
    return records,'synthetic AFC-mapped', ['Generated examples; not actual AFC outcomes.']


def train(epochs=35):
    records,source,notes=_examples()
    x=np.array([delay_feature_vector(*r[:-1]) for r in records],dtype=np.float32)
    y=np.array([r[-1] for r in records],dtype=np.float32)
    rng=np.random.default_rng(42); ix=rng.permutation(len(x)); cut=int(len(x)*0.8); tr,te=ix[:cut],ix[cut:]
    tf.keras.utils.set_random_seed(42)
    model=tf.keras.Sequential([tf.keras.layers.Input((len(FEATURE_NAMES),)),tf.keras.layers.Dense(32,activation='relu'),tf.keras.layers.Dense(16,activation='relu'),tf.keras.layers.Dense(1,activation='sigmoid')])
    model.compile(optimizer=tf.keras.optimizers.Adam(0.003),loss='binary_crossentropy')
    for _ in range(epochs):
        for batch in np.array_split(rng.permutation(tr), max(1,math.ceil(len(tr)/64))): model.train_on_batch(x[batch],y[batch])
    probs=np.asarray(model(x[te],training=False)).reshape(-1); pred=probs>=0.5; truth=y[te].astype(bool)
    tp=int(np.sum(pred & truth)); fp=int(np.sum(pred & ~truth)); fn=int(np.sum(~pred & truth)); tn=int(np.sum(~pred & ~truth))
    precision=tp/(tp+fp) if tp+fp else 0.; recall=tp/(tp+fn) if tp+fn else 0.
    metrics={'accuracy':round(float(np.mean(pred==truth)),4),'precision':round(precision,4),'recall':round(recall,4),'f1':round(2*precision*recall/(precision+recall),4) if precision+recall else 0.,'confusion_matrix':{'tp':tp,'fp':fp,'fn':fn,'tn':tn},'train_rows':len(tr),'test_rows':len(te),'split':'random 80/20; seeded','data_source':source,'notes':notes,'disclaimer':'Demo proxy model; not validated on AFC deliveries.'}
    settings.delay_model_path.parent.mkdir(parents=True,exist_ok=True)
    tmp=settings.delay_model_path.with_name(settings.delay_model_path.stem+'.tmp.keras'); model.save(tmp); tmp.replace(settings.delay_model_path)
    settings.delay_meta_path.write_text(json.dumps({'features':FEATURE_NAMES,'metrics':metrics},indent=2)); _load.cache_clear()
    return metrics


@lru_cache(maxsize=1)
def _load():
    if not settings.delay_model_path.exists() or not settings.delay_meta_path.exists(): raise ApiError(503,'model_not_trained','Delay model missing. Run backend/train_models.py.')
    return tf.keras.models.load_model(settings.delay_model_path,compile=False),json.loads(settings.delay_meta_path.read_text())


def predict(db, request: DelayRequest) -> dict:
    item=get_item(db,request.sku_code); get_plant(db,request.plant_code)
    if item.item_type!='finished': raise ApiError(422,'not_a_finished_sku','Delay prediction expects a finished AFC SKU.',{'sku_code':request.sku_code})
    depth,count=complexity(db,item)
    vector=delay_feature_vector(request.quantity,depth,count,request.lead_time_days,request.customization,request.shipping_mode,request.plant_code)
    with MODEL_LOCK:
        model,meta=_load(); p=float(model(np.asarray([vector],dtype=np.float32),training=False).numpy()[0,0])
    p=min(1.,max(0.,p)); tier='high' if p>=0.7 else 'medium' if p>=0.4 else 'low'
    return {'sku_code':request.sku_code,'delay_probability':round(p,4),'risk_tier':tier,'features_used':{'quantity':request.quantity,'bom_depth':depth,'component_count':count,'lead_time_days':request.lead_time_days,'customization':request.customization,'shipping_mode':request.shipping_mode,'plant_code':request.plant_code,'normalized_vector':dict(zip(FEATURE_NAMES,vector))},'model_metrics':meta['metrics']}
