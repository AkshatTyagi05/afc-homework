"""Additive, illustrative MRP data. Existing inventory is the only stock ledger."""
from datetime import date, datetime
from sqlalchemy import JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.models import Base


class WorkCenter(Base):
    __tablename__ = 'enterprise_work_centers'
    __table_args__ = (CheckConstraint('capacity_hours_per_day >= 0'), UniqueConstraint('plant_id', 'code'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey('plants.id'), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    capacity_hours_per_day: Mapped[float] = mapped_column(Float)


class RoutingStep(Base):
    __tablename__ = 'enterprise_routing_steps'
    __table_args__ = (UniqueConstraint('item_id', 'sequence'), CheckConstraint('hours_per_unit > 0'), CheckConstraint('yield_rate > 0 AND yield_rate <= 1'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey('items.id'), index=True)
    work_center_id: Mapped[int] = mapped_column(ForeignKey('enterprise_work_centers.id'))
    sequence: Mapped[int] = mapped_column(Integer)
    hours_per_unit: Mapped[float] = mapped_column(Float)
    yield_rate: Mapped[float] = mapped_column(Float, default=1.0)


class ItemPolicy(Base):
    __tablename__ = 'enterprise_item_policies'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey('items.id'), unique=True, index=True)
    safety_stock: Mapped[float] = mapped_column(Float, default=0)
    vendor: Mapped[str | None] = mapped_column(String(160), nullable=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hardware_kit: Mapped[bool] = mapped_column(Boolean, default=False)
    material_grade_assumption: Mapped[str | None] = mapped_column(String(200), nullable=True)


class CapacityReservation(Base):
    """Hours already committed to a center on one calendar day, not another stock ledger."""
    __tablename__ = 'enterprise_capacity_reservations'
    __table_args__ = (CheckConstraint('hours >= 0'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_center_id: Mapped[int] = mapped_column(ForeignKey('enterprise_work_centers.id'), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    hours: Mapped[float] = mapped_column(Float)
    reference: Mapped[str] = mapped_column(String(160), default='')


class TelemetryLog(Base):
    """UTC observation; source and simulation are supplied provenance, not verified."""
    __tablename__ = 'enterprise_telemetry_logs'
    __table_args__ = (CheckConstraint('capacity_factor >= 0 AND capacity_factor <= 1'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_center_id: Mapped[int] = mapped_column(ForeignKey('enterprise_work_centers.id'), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    anomaly: Mapped[bool] = mapped_column(Boolean)
    capacity_factor: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(160))
    is_simulated: Mapped[bool] = mapped_column(Boolean)
    model_version: Mapped[str | None] = mapped_column(String(160), nullable=True)
    raw_values_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reconstruction_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
