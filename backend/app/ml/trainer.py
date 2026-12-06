"""Train synthetic demo models and evaluate on independent synthetic holdouts."""
import json
import time
import uuid
from datetime import datetime, timezone
import numpy as np
import joblib
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import mean_absolute_error, mean_squared_error, roc_auc_score, precision_score, recall_score, confusion_matrix
from app.ml.runtime import tf
from app.ml import registry

SEED = 416
MODES = ['Road LTL', 'Dedicated truck', 'Installation crew']
PLANTS = ['GN-ECOTECH-12', 'OTHER']
QUANTILES = tf.constant([.1, .5, .9], dtype=tf.float32)

def pinball(y_true, y_pred):
    error = y_true[..., None] - y_pred
    return tf.reduce_mean(tf.maximum(QUANTILES * error, (QUANTILES - 1) * error))

def batches(model, x, y, epochs, batch_size=64):
    rng = np.random.default_rng(SEED)
    n = len(y[0] if isinstance(y, list) else y)
    for _ in range(epochs):
        for idx in np.array_split(rng.permutation(n), max(1, (n + batch_size - 1) // batch_size)):
            xx = [v[idx] for v in x] if isinstance(x, list) else x[idx]
            yy = [v[idx] for v in y] if isinstance(y, list) else y[idx]
            model.train_on_batch(xx, yy)

def forecast_model():
    inp = tf.keras.Input((8, 1), name='history')
    seq = tf.keras.layers.Bidirectional(tf.keras.layers.LSTM(12, return_sequences=True))(inp)
    attention = tf.keras.layers.Attention(name='temporal_attention')([seq, seq])
    x = tf.keras.layers.GlobalAveragePooling1D()(attention)
    x = tf.keras.layers.Dense(32, activation='relu')(x)
    out = tf.keras.layers.Reshape((12, 3))(tf.keras.layers.Dense(36)(x))
    model = tf.keras.Model(inp, out, name='bilstm_attention_quantiles')
    model.compile(optimizer=tf.keras.optimizers.Adam(.003), loss=pinball)
    return model

def risk_model():
    core_in = tf.keras.Input((10,), name='continuous_with_embeddings')
    a = tf.keras.layers.Dense(24, activation='relu')(core_in)
    b = tf.keras.layers.Dense(24, activation='relu')(a)
    b = tf.keras.layers.Dense(24)(b)
    residual = tf.keras.layers.Activation('relu')(tf.keras.layers.Add()([a, b]))
    logit = tf.keras.layers.Dense(1, name='logit')(residual)
    delay = tf.keras.layers.Dense(1, activation='softplus', name='expected_delay')(residual)
    out = tf.keras.layers.Concatenate()([logit, delay])
    core = tf.keras.Model(core_in, out, name='risk_core')
    numeric = tf.keras.Input((5,), name='numeric')
    mode = tf.keras.Input((1,), dtype='int32', name='mode')
    plant = tf.keras.Input((1,), dtype='int32', name='plant')
    me = tf.keras.layers.Flatten()(tf.keras.layers.Embedding(3, 3, name='mode_embedding')(mode))
    pe = tf.keras.layers.Flatten()(tf.keras.layers.Embedding(2, 2, name='plant_embedding')(plant))
    predictions = core(tf.keras.layers.Concatenate()([numeric, me, pe]))
    model = tf.keras.Model([numeric, mode, plant], predictions, name='residual_tabular_risk')
    def loss(y_true, y_pred):
        return tf.reduce_mean(tf.nn.sigmoid_cross_entropy_with_logits(labels=y_true[:, 0], logits=y_pred[:, 0]) + .04 * tf.square(y_true[:, 1] - y_pred[:, 1]))
    model.compile(optimizer=tf.keras.optimizers.Adam(.004), loss=loss)
    return model

def telemetry_model():
    inp = tf.keras.Input((4,))
    x = tf.keras.layers.GaussianNoise(.15)(inp)
    x = tf.keras.layers.Dense(8, activation='relu')(x)
    x = tf.keras.layers.Dense(2, activation='tanh')(x)
    x = tf.keras.layers.Dense(8, activation='relu')(x)
    out = tf.keras.layers.Dense(4)(x)
    m = tf.keras.Model(inp, out, name='denoising_autoencoder')
    m.compile(optimizer=tf.keras.optimizers.Adam(.004), loss='mse')
    return m

def build_data(rng):
    n = 720
    level = rng.uniform(15, 100, (n, 1)); trend = rng.normal(0, .12, (n, 1))
    time_axis = np.arange(20)[None, :]
    values = np.maximum(0, level + trend * time_axis + 5*np.sin(time_axis/2 + rng.uniform(0, 6.28, (n,1))) + rng.normal(0, 4, (n,20)))
    fx, fy = (values[:, :8, None] / 100).astype('float32'), (values[:, 8:] / 100).astype('float32')
    n = 1200
    raw = np.column_stack([rng.uniform(1,120,n), rng.integers(1,6,n), rng.integers(2,40,n), rng.uniform(2,45,n), rng.uniform(0,1,n)]).astype('float32')
    mode = rng.integers(0,3,n).astype('int32'); plant = rng.integers(0,2,n).astype('int32')
    z = -3.1 + .013*raw[:,0] + .12*raw[:,1] + .02*raw[:,2] + .035*raw[:,3] + .5*raw[:,4] + .3*(mode==2) + .2*plant
    p = 1/(1+np.exp(-z)); label = (rng.random(n)<p).astype('float32')
    delay = np.maximum(0, 1 + 4*p + 1.5*label + rng.normal(0,.6,n)).astype('float32')
    n = 1000
    latent = rng.normal(0,1,(n,2))
    sensor = np.column_stack([65+4*latent[:,0], 2+.35*latent[:,1], 100+8*latent[:,0]+3*latent[:,1], .65+.07*latent[:,1]]) + rng.normal(0,[1,.08,2,.015],(n,4))
    return fx, fy, raw, mode, plant, np.column_stack([label, delay]).astype('float32'), sensor.astype('float32')

def reg_metrics(y, p):
    return {'mae': float(mean_absolute_error(y, p)), 'rmse': float(np.sqrt(mean_squared_error(y,p)))}

def train():
    start = time.perf_counter()
    tf.keras.utils.set_random_seed(SEED)
    try: tf.config.experimental.enable_op_determinism()
    except (AttributeError, RuntimeError): pass
    rng = np.random.default_rng(SEED)
    fx, fy, raw, mode, plant, ry, sensor = build_data(rng)
    f = forecast_model(); batches(f, fx[:576], fy[:576], 12)
    fp = np.maximum(0, np.sort(f(fx[576:], training=False).numpy(), axis=-1))*100
    actual = fy[576:]*100
    forecast_metrics = {**reg_metrics(actual.reshape(-1),fp[:,:,1].reshape(-1)), 'coverage_p10_p90': float(np.mean((actual>=fp[:,:,0]) & (actual<=fp[:,:,2]))), 'test_samples': len(actual), 'note': 'Per-week quantiles sorted after inference; coverage is empirical and uncalibrated.'}
    scaler = StandardScaler().fit(raw[:960]); rx = scaler.transform(raw).astype('float32')
    r = risk_model(); batches(r, [rx[:960],mode[:960,None],plant[:960,None]], ry[:960], 18)
    rpred = r([rx[960:],mode[960:,None],plant[960:,None]],training=False).numpy()
    probs = tf.sigmoid(rpred[:,0]).numpy(); labels=ry[960:,0].astype(int); hard=(probs>=.5).astype(int)
    risk_metrics = {'roc_auc': float(roc_auc_score(labels,probs)), 'precision':float(precision_score(labels,hard,zero_division=0)), 'recall':float(recall_score(labels,hard,zero_division=0)), 'confusion_matrix':confusion_matrix(labels,hard,labels=[0,1]).tolist(), 'confusion_matrix_order':['not_delayed','delayed'], 'delay_days':reg_metrics(ry[960:,1],rpred[:,1]), 'test_samples':len(labels)}
    ts = StandardScaler().fit(sensor[:700]); tx=ts.transform(sensor).astype('float32')
    t=telemetry_model(); batches(t, tx[:700], tx[:700], 20)
    val_err=np.mean((t(tx[700:850],training=False).numpy()-tx[700:850])**2,axis=1); threshold=float(np.quantile(val_err,.95))
    hold=tx[850:]; hold_err=np.mean((t(hold,training=False).numpy()-hold)**2,axis=1)
    fault=sensor[850:].copy(); fault[:,1]+=2.0; faultx=ts.transform(fault).astype('float32'); fault_err=np.mean((t(faultx,training=False).numpy()-faultx)**2,axis=1)
    y=np.r_[np.zeros(len(hold)), np.ones(len(hold))].astype(int); scores=np.r_[hold_err,fault_err]; cls=(scores>threshold).astype(int)
    telemetry_metrics={'threshold':threshold, 'threshold_basis':'95th percentile of separate normal synthetic validation set', 'roc_auc':float(roc_auc_score(y,scores)), 'precision':float(precision_score(y,cls,zero_division=0)), 'recall':float(recall_score(y,cls,zero_division=0)), 'confusion_matrix':confusion_matrix(y,cls,labels=[0,1]).tolist(), 'confusion_matrix_order':['normal','simulated_bearing_fault'], 'test_samples':len(y)}
    version=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]
    d=registry.ROOT/version; d.mkdir(parents=True,exist_ok=False)
    for name, model in [('forecast',f),('risk',r),('telemetry',t)]: model.save(d / f'{name}.keras')
    joblib.dump({'risk_scaler':scaler,'telemetry_scaler':ts,'modes':MODES,'plants':PLANTS,'telemetry_threshold':threshold,'forecast_scale':100.}, d/'preprocessing.joblib')
    metrics={'model_version':version,'data_source':'synthetic demo data, not real AFC observations','seed':SEED,'validation':'Independent held-out synthetic samples; not production validation.', 'forecast':forecast_metrics,'risk':risk_metrics,'telemetry':telemetry_metrics,'training_seconds':float(time.perf_counter()-start)}
    (d/'metrics.json').write_text(json.dumps(metrics,indent=2,allow_nan=False))
    temp=registry.ROOT / ('CURRENT.'+uuid.uuid4().hex+'.tmp'); temp.write_text(version); temp.replace(registry.ROOT/'CURRENT')
    print(json.dumps(metrics,indent=2))
    return metrics

if __name__ == '__main__': train()
