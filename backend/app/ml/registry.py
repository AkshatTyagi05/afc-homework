"""Versioned, isolated enterprise model registry; never touches legacy models."""
from pathlib import Path
import json
import os
import joblib
from app.ml.runtime import tf

ROOT = Path(os.environ.get('ENTERPRISE_ML_DIR', Path(__file__).resolve().parents[2] / 'models' / 'enterprise_versions'))

class ModelsUnavailable(RuntimeError):
    pass

def current_dir():
    pointer = ROOT / 'CURRENT'
    if not pointer.is_file():
        raise ModelsUnavailable('Enterprise models not trained. Run python -m ml.trainer from backend.')
    name = pointer.read_text().strip()
    if not name or Path(name).name != name:
        raise ModelsUnavailable('Invalid enterprise model version pointer.')
    path = ROOT / name
    if not (path / 'metrics.json').is_file():
        raise ModelsUnavailable('Enterprise model version is incomplete.')
    return path

def load_bundle():
    p = current_dir()
    try:
        # compile=False means registered custom loss is not needed for inference.
        models = {n: tf.keras.models.load_model(p / f'{n}.keras', compile=False) for n in ('forecast','risk','telemetry')}
        return models, joblib.load(p / 'preprocessing.joblib'), json.loads((p / 'metrics.json').read_text())
    except (OSError, ValueError, KeyError) as exc:
        raise ModelsUnavailable(f'Enterprise model artifacts cannot be loaded: {exc}') from exc
