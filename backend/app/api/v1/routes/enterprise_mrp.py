"""Opt-in additive enterprise routes; the existing application must mount router."""
from datetime import date
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.services.mrp_engine import overview, simulate_mrp

router = APIRouter(prefix='/enterprise', tags=['enterprise-mrp'])


class ProjectItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    sku_code: str = Field(min_length=1, max_length=64)
    quantity: float = Field(gt=0)
    finish: str | None = None
    dimensions: dict[str, Any] | str | None = None


class Zone(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=160)
    site_ready: bool
    installation_date: date | None = None
    items: list[ProjectItem] = Field(min_length=1)


class MRPRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    project_name: str = Field(min_length=1, max_length=160)
    installation_date: date
    zones: list[Zone] = Field(min_length=1)
    safety_stock: dict[str, float] = Field(default_factory=dict)
    as_of_date: date | None = None
    transit_days: int = Field(default=0, ge=0, le=3650, strict=True)
    installation_days: int = Field(default=0, ge=0, le=3650, strict=True)
    qa_days: int = Field(default=0, ge=0, le=3650, strict=True)


@router.get('/overview')
def enterprise_overview(as_of_date: date | None = None, db: Session = Depends(get_db)):
    return overview(db, as_of_date)


@router.post('/mrp/simulate')
def mrp_simulate(request: MRPRequest, db: Session = Depends(get_db)):
    try:
        return simulate_mrp(db, request.model_dump(mode='json', exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
