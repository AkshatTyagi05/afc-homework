from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Plant(Base):
    __tablename__ = "plants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    city: Mapped[str] = mapped_column(String(80))


class Item(Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(80))
    line: Mapped[str] = mapped_column(String(80))
    item_type: Mapped[str] = mapped_column(String(20), index=True)
    uom: Mapped[str] = mapped_column(String(16))
    standard_cost: Mapped[float] = mapped_column(Float, default=0)

    components: Mapped[list[BomLine]] = relationship(
        back_populates="parent",
        foreign_keys="BomLine.parent_item_id",
    )


class BomLine(Base):
    __tablename__ = "bom_lines"
    __table_args__ = (UniqueConstraint("parent_item_id", "component_item_id", name="uq_bom_edge"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    component_item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    qty_per: Mapped[float] = mapped_column(Float)

    parent: Mapped[Item] = relationship(foreign_keys=[parent_item_id], back_populates="components")
    component: Mapped[Item] = relationship(foreign_keys=[component_item_id])


class Inventory(Base):
    __tablename__ = "inventory"
    __table_args__ = (UniqueConstraint("item_id", "plant_id", name="uq_inventory_item_plant"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"), index=True)
    on_hand: Mapped[float] = mapped_column(Float, default=0)
    allocated: Mapped[float] = mapped_column(Float, default=0)


class DemandPoint(Base):
    __tablename__ = "demand_points"
    __table_args__ = (UniqueConstraint("sku_code", "week_start", name="uq_demand_sku_week"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku_code: Mapped[str] = mapped_column(String(64), index=True)
    week_start: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[float] = mapped_column(Float)


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(32))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")


class SyncLog(Base):
    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    entity_types: Mapped[str] = mapped_column(String(120))
    request_payload: Mapped[str] = mapped_column(Text)
    netsuite_payload: Mapped[str] = mapped_column(Text)
    response_payload: Mapped[str] = mapped_column(Text, default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
