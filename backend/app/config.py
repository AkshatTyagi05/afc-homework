from __future__ import annotations

import os
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
DATA_DIR = BACKEND_ROOT / "data"
MODEL_DIR = BACKEND_ROOT / "models"
KAGGLE_DIR = DATA_DIR / "kaggle"


def load_dotenv() -> None:
    for path in (PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"):
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


load_dotenv()
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODEL_DIR.mkdir(parents=True, exist_ok=True)

_default_db = DATA_DIR / "smartbom.db"


class Settings:
    mock_netsuite: bool = _bool("MOCK_NETSUITE", True)
    live_netsuite: bool = _bool("LIVE_NETSUITE", False)
    netsuite_base_url: str = os.getenv("NETSUITE_BASE_URL", "")
    netsuite_account_id: str = os.getenv("NETSUITE_ACCOUNT_ID", "")
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{_default_db}")
    cors_origins: list[str] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if origin.strip()
    ]
    demand_model_path: Path = MODEL_DIR / "demand_forecaster.keras"
    delay_model_path: Path = MODEL_DIR / "delay_risk.keras"
    demand_meta_path: Path = MODEL_DIR / "demand_meta.json"
    delay_meta_path: Path = MODEL_DIR / "delay_meta.json"


settings = Settings()
