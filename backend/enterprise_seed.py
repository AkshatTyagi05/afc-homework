"""Add illustrative MRP configuration; never overwrites existing rows or stock.

Run baseline seed first, then: .venv/bin/python backend/enterprise_seed.py
This does not seed telemetry, actual orders, real vendors, or verified AFC routing.
"""
from sqlalchemy import inspect, select
from app.db.models import Base, Item, Plant
from app.db.session import SessionLocal, engine
from app.db.enterprise_models import CapacityReservation, ItemPolicy, RoutingStep, TelemetryLog, WorkCenter


def seed():
    if not {'plants', 'items', 'bom_lines', 'inventory'} <= set(inspect(engine).get_table_names()):
        raise RuntimeError('Run backend/seed.py first to create the baseline tables and demo catalog')
    for model in (WorkCenter, RoutingStep, ItemPolicy, CapacityReservation, TelemetryLog):
        model.__table__.create(engine, checkfirst=True)
    db = SessionLocal()
    try:
        plants = {p.code: p for p in db.scalars(select(Plant))}
        if not {'GN-ECOTECH-12', 'GN-ECOTECH-II'} <= plants.keys():
            raise RuntimeError('Run backend/seed.py first to create both demo plants')
        # Center names, assignment, rates, yields and vendor names are sample assumptions.
        specs = [
            ('GN-ECOTECH-12', 'U1-BEAM-SAW', 'Beam Saw', 16),
            ('GN-ECOTECH-12', 'U1-CNC-ROUTER', 'CNC Router', 16),
            ('GN-ECOTECH-12', 'U1-PVC-EDGE', 'PVC Edge Bending', 16),
            ('GN-ECOTECH-12', 'U1-SALVAGNINI', 'Salvagnini Sheet Metal Automation', 16),
            ('GN-ECOTECH-12', 'U1-LASER', 'Laser Cutting', 16),
            ('GN-ECOTECH-12', 'U1-TABLETOP', 'Automatic Table-Top Line', 16),
            ('GN-ECOTECH-12', 'U1-POWDER', 'Nano-Tech Powder Coating', 16),
            ('GN-ECOTECH-II', 'U2-FOAM', 'Foam moulding', 16),
            ('GN-ECOTECH-II', 'U2-UPHOLSTERY', 'Upholstery', 16),
            ('GN-ECOTECH-II', 'U2-GAS-CASTOR', 'Gas-lift/castor assembly', 16),
            ('GN-ECOTECH-II', 'U2-BIFMA-QA', 'BIFMA X5.1 lab QA', 8),
        ]
        centers = {}
        for plant_code, code, name, capacity in specs:
            plant = plants[plant_code]
            row = db.scalar(select(WorkCenter).where(WorkCenter.plant_id == plant.id, WorkCenter.code == code))
            if row is None:
                row = WorkCenter(plant_id=plant.id, code=code, name=name, capacity_hours_per_day=capacity)
                db.add(row); db.flush()
            centers[code] = row
        for item in db.scalars(select(Item)):
            if not db.scalar(select(ItemPolicy).where(ItemPolicy.item_id == item.id)):
                is_raw = item.item_type == 'raw'
                grade = {'RM-PRELAM-BOARD': 'BWR-grade board (illustrative; unverified)',
                         'RM-CRCA-STEEL': 'CRCA steel (illustrative; unverified)'}.get(item.sku_code)
                db.add(ItemPolicy(item_id=item.id, safety_stock=0, vendor='Illustrative supplier' if is_raw else None,
                                  lead_time_days=7 if is_raw else None, material_grade_assumption=grade,
                                  hardware_kit=item.sku_code in ('RM-FASTENER', 'RM-HINGE', 'RM-HANDLE')))
            if item.item_type not in ('finished', 'assembly'):
                continue
            if db.scalar(select(RoutingStep.id).where(RoutingStep.item_id == item.id).limit(1)):
                continue
            # These are hypothetical operations, rates and yields, not actual plant routing.
            seating = item.category in ('Seating', 'Soft Seating')
            if item.item_type == 'finished' and seating:
                first = 'U2-UPHOLSTERY' if item.category == 'Soft Seating' else 'U2-GAS-CASTOR'
                choices = [(first, 0.35, 0.99), ('U2-BIFMA-QA', 0.15, 0.99)]
            elif item.item_type == 'finished':
                first = 'U1-POWDER' if any(x in item.sku_code for x in ('METAL', 'COMPACTOR', 'LOCKER')) else 'U1-TABLETOP'
                choices = [(first, 0.35, 0.99)]
            elif item.sku_code == 'SA-CHAIR-BASE':
                choices = [('U2-GAS-CASTOR', 0.35, 0.97)]
            elif item.sku_code == 'SA-CHAIR-SEAT':
                choices = [('U2-FOAM', 0.25, 0.97), ('U2-UPHOLSTERY', 0.3, 0.98)]
            elif any(x in item.sku_code for x in ('STEEL', 'METAL')):
                choices = [('U1-LASER', 0.2, 0.98), ('U1-SALVAGNINI', 0.3, 0.98), ('U1-POWDER', 0.15, 0.99)]
            else:
                choices = [('U1-BEAM-SAW', 0.2, 0.98), ('U1-CNC-ROUTER', 0.2, 0.98), ('U1-PVC-EDGE', 0.15, 0.99)]
            for sequence, (code, hours, yield_rate) in enumerate(choices, 1):
                db.add(RoutingStep(item_id=item.id, work_center_id=centers[code].id,
                                   sequence=sequence, hours_per_unit=hours, yield_rate=yield_rate))
        db.commit()
        print('Illustrative enterprise configuration added; existing data was preserved; no telemetry was seeded.')
    except Exception:
        db.rollback(); raise
    finally:
        db.close()


if __name__ == '__main__':
    seed()
