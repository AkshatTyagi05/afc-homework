from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class PlantOut(BaseModel):
    code: str
    name: str
    city: str


class SkuOut(BaseModel):
    sku_code: str
    name: str
    category: str
    line: str
    uom: str
    item_type: str


class SkuListResponse(BaseModel):
    plants: list[PlantOut]
    skus: list[SkuOut]
    data_mode: str


class BomNode(BaseModel):
    sku_code: str
    name: str
    item_type: str
    uom: str
    qty_per: float
    children: list[BomNode] = Field(default_factory=list)


class SimulateBomRequest(BaseModel):
    sku_code: str = Field(min_length=3, max_length=64)
    quantity: int = Field(gt=0, le=500)
    plant_code: str = Field(min_length=2, max_length=32)
    target_delivery_date: date


class BomExplosionLine(BaseModel):
    level: int
    parent_sku: str
    sku_code: str
    name: str
    item_type: str
    uom: str
    qty_per: float
    required_qty: float
    total_required: float
    on_hand: float
    allocated: float
    available: float
    deficit: float


class SimulateBomResponse(BaseModel):
    sku_code: str
    sku_name: str
    quantity: int
    plant_code: str
    plant_name: str
    target_delivery_date: date
    lines: list[BomExplosionLine]
    deficit_count: int
    has_deficit: bool


class ForecastRequest(BaseModel):
    sku_code: str = Field(min_length=3, max_length=64)
    horizon_weeks: int = Field(default=8, ge=1, le=16)
    include_components: bool = True


class ForecastPoint(BaseModel):
    week_start: date
    quantity: float
    source: Literal["history", "forecast"]


class ComponentForecast(BaseModel):
    sku_code: str
    name: str
    uom: str
    qty_per_parent: float
    total_forecast_qty: float


class ForecastResponse(BaseModel):
    sku_code: str
    sku_name: str
    horizon_weeks: int
    metrics: dict
    series: list[ForecastPoint]
    components: list[ComponentForecast]
    data_note: str


class DelayRequest(BaseModel):
    sku_code: str = Field(min_length=3, max_length=64)
    quantity: int = Field(gt=0, le=500)
    plant_code: str
    shipping_mode: Literal["Road LTL", "Dedicated truck", "Installation crew"]
    lead_time_days: int = Field(ge=1, le=60)
    customization: float = Field(ge=0, le=1)
    target_delivery_date: date | None = None


class DelayResponse(BaseModel):
    sku_code: str
    delay_probability: float
    risk_tier: Literal["low", "medium", "high"]
    features_used: dict
    model_metrics: dict


class SyncOrderRequest(BaseModel):
    sku_code: str = Field(min_length=3, max_length=64)
    quantity: int = Field(gt=0, le=500)
    plant_code: str
    customer_name: str = Field(default="AFC Corporate Fit-out Demo", min_length=2, max_length=120)
    target_delivery_date: date
    shipping_mode: Literal["Road LTL", "Dedicated truck", "Installation crew"] = "Road LTL"
    idempotency_key: str | None = Field(default=None, max_length=80)
    force_error: bool = False
    retry: bool = False


class SyncOrderResponse(BaseModel):
    sync_id: int
    status: str
    attempt: int
    idempotency_key: str
    entities: list[str]
    local_order: dict
    netsuite_payload: dict
    response: dict | None
    diff: list[dict]
    error: str | None


class SyncLogOut(BaseModel):
    id: int
    idempotency_key: str
    status: str
    attempt: int
    entity_types: list[str]
    error_message: str
    created_at: datetime
    local_order: dict
    netsuite_payload: dict
    response: dict | None
    diff: list[dict]


class SyncLogList(BaseModel):
    logs: list[SyncLogOut]
