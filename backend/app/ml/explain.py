"""Integrated gradients in risk-logit units, with an explicit vector baseline."""
import numpy as np
from app.ml.runtime import tf

FEATURES = ['quantity', 'bom_depth', 'component_count', 'lead_time_days', 'customization', 'shipping_mode', 'plant_code']

def integrated_gradients(risk, numeric, mode, plant, steps=128):
    # Categorical embeddings are interpolated, not discrete IDs. All-zero
    # embeddings are an artificial reference, not necessarily a real category.
    mode_e = risk.get_layer('mode_embedding')(tf.constant([[mode]], tf.int32)).numpy().reshape(-1)
    plant_e = risk.get_layer('plant_embedding')(tf.constant([[plant]], tf.int32)).numpy().reshape(-1)
    x = np.concatenate([np.asarray(numeric, dtype=np.float32), mode_e, plant_e]).astype('float32')
    baseline = np.zeros_like(x)
    core = risk.get_layer('risk_core')
    alphas = tf.linspace(0., 1., steps + 1)[:, None]
    points = tf.convert_to_tensor(baseline[None, :] + alphas * (x - baseline)[None, :])
    with tf.GradientTape() as tape:
        tape.watch(points)
        logits = core(points, training=False)[:, 0]
    grads = tape.gradient(logits, points).numpy()
    # Composite trapezoid quadrature; completeness error is reported, not hidden.
    attrs = (x - baseline) * ((grads[0] + grads[-1] + 2 * grads[1:-1].sum(axis=0)) / (2 * steps))
    values = list(attrs[:5]) + [attrs[5:8].sum(), attrs[8:10].sum()]
    base_logit = float(core(tf.constant(baseline[None, :]), training=False)[0, 0])
    pred_logit = float(core(tf.constant(x[None, :]), training=False)[0, 0])
    return {'target': 'logit', 'baseline_logit': base_logit, 'prediction_logit': pred_logit,
            'attributions': [{'feature': f, 'attribution': float(v)} for f, v in zip(FEATURES, values)],
            'completeness_error': float(pred_logit - base_logit - np.sum(values)),
            'baseline_description': 'Training-mean standardized numeric inputs and zero category embeddings (an artificial reference).'}
