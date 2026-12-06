"""Seed local demo data without deleting existing orders or overwriting existing rows.

Run from project root: .venv/bin/python backend/seed.py
Optional CSVs: backend/data/kaggle/**/*superstore*.csv and *dataco*.csv.
"""
from __future__ import annotations

import math
import random
from datetime import date, timedelta
from sqlalchemy import select

from app.db.models import Base, BomLine, DataSource, DemandPoint, Inventory, Item, Plant
from app.db.session import engine, SessionLocal
from app.ml.datasets import dataco_records, superstore_weekly

# Names and SKUs are demo mappings, not an authoritative AFC catalog.
FINISHED = [
 ('AFC-WS-PANELPRO-1200','Panel Pro 1200 workstation','Workstations','Panel Pro','panel','tables',22),
 ('AFC-WS-ADAPTABLE-1500','Adaptable 1500 height-adjustable desk','Workstations','Adaptable','adjust','tables',13),
 ('AFC-WS-DESKING-1400','Desking Series 1400','Workstations','Desking Series','desk','tables',18),
 ('AFC-CH-MESH-ERG01','Ergonomic mesh office chair','Seating','Mesh Office Chairs','chair','chairs',30),
 ('AFC-CH-LEATHER-01','Leather office chair','Seating','Leather Office Chairs','chair','chairs',12),
 ('AFC-CH-TRAINING-01','Training room chair','Seating','Training Room Chairs','chair','chairs',20),
 ('AFC-CH-CAFETERIA-01','Cafeteria chair','Seating','Cafeteria Chairs','chair','chairs',16),
 ('AFC-CH-NUVORA-01','Nuvora office chair','Seating','Nuvora','chair','chairs',15),
 ('AFC-TB-MEETING-2400','Meeting and conference table','Tables','Meeting and Conference Tables','desk','tables',7),
 ('AFC-TB-CAFE-1200','Cafeteria table','Tables','Cafeteria Tables','desk','tables',9),
 ('AFC-ST-PRELAM-3D','Prelam three-door storage','Storage','Prelam Storage Units','storage','bookcases',11),
 ('AFC-ST-METAL-2D','Metal storage unit','Storage','Metal Storage Units','metal','bookcases',8),
 ('AFC-ST-COMPACTOR-01','Compactor storage module','Storage','Compactor Storage Systems','metal','bookcases',5),
 ('AFC-ST-LOCKER-6D','Six-door office locker','Storage','Office Lockers','metal','bookcases',9),
 ('AFC-SOFT-LOUNGE-01','Lounge soft seating','Soft Seating','Soft Seating','soft','chairs',6),
]
RAW = [
 ('RM-PRELAM-BOARD','Prelaminated board','sheet',1600),('RM-CRCA-STEEL','CRCA steel tube','kg',110),
 ('RM-EDGE-BAND','PVC edge banding','m',25),('RM-FASTENER','Fastener set','set',35),
 ('RM-GAS-LIFT','Chair gas lift','ea',500),('RM-MESH','Chair mesh fabric','m',220),
 ('RM-FOAM','Upholstery foam','m',250),('RM-FABRIC','Upholstery fabric','m',300),
 ('RM-CASTER','Chair caster','ea',80),('RM-MOTOR','Height-adjustment motor','ea',4500),
 ('RM-HINGE','Cabinet hinge','ea',80),('RM-HANDLE','Cabinet handle','ea',120),
]
ASSEMBLIES = [
 ('SA-WORKTOP','Prelam worktop', [('RM-PRELAM-BOARD',1.2),('RM-EDGE-BAND',5),('RM-FASTENER',2)]),
 ('SA-STEEL-FRAME','Welded CRCA frame',[('RM-CRCA-STEEL',9),('RM-FASTENER',4)]),
 ('SA-PANEL','Partition panel',[('RM-PRELAM-BOARD',0.8),('RM-EDGE-BAND',3),('RM-FASTENER',2)]),
 ('SA-CHAIR-BASE','Chair base and lift',[('RM-CRCA-STEEL',3),('RM-GAS-LIFT',1),('RM-CASTER',5),('RM-FASTENER',3)]),
 ('SA-CHAIR-SEAT','Upholstered chair seat',[('RM-FOAM',0.8),('RM-FABRIC',1),('RM-FASTENER',2)]),
 ('SA-STORAGE-CARCASS','Storage carcass',[('RM-PRELAM-BOARD',2.5),('RM-EDGE-BAND',7),('RM-FASTENER',6)]),
 ('SA-METAL-CARCASS','Metal carcass',[('RM-CRCA-STEEL',22),('RM-FASTENER',8)]),
]
RECIPES = {
 'panel':[('SA-WORKTOP',1),('SA-STEEL-FRAME',1),('SA-PANEL',1)],
 'adjust':[('SA-WORKTOP',1),('SA-STEEL-FRAME',1),('RM-MOTOR',2)],
 'desk':[('SA-WORKTOP',1),('SA-STEEL-FRAME',1)],
 'chair':[('SA-CHAIR-BASE',1),('SA-CHAIR-SEAT',1),('RM-MESH',1.2)],
 'storage':[('SA-STORAGE-CARCASS',1),('RM-HINGE',6),('RM-HANDLE',3)],
 'metal':[('SA-METAL-CARCASS',1),('RM-HINGE',4),('RM-HANDLE',2)],
 'soft':[('SA-STEEL-FRAME',1),('RM-FOAM',3),('RM-FABRIC',4)],
}


def seed():
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        plants = {}
        for code, name in [('GN-ECOTECH-12','Ecotech 12'),('GN-ECOTECH-II','Ecotech-II / Udyog Vihar')]:
            obj = db.scalar(select(Plant).where(Plant.code == code))
            if not obj:
                obj = Plant(code=code,name=name,city='Greater Noida'); db.add(obj); db.flush()
            plants[code] = obj
        items = {}
        definitions = [(s,n,c,l,'finished','ea',5000.) for s,n,c,l,*_ in FINISHED]
        definitions += [(s,n,'Components','Raw materials','raw',u,float(cost)) for s,n,u,cost in RAW]
        definitions += [(s,n,'Components','Subassemblies','assembly','ea',1000.) for s,n,_ in ASSEMBLIES]
        for sku,name,cat,line,typ,uom,cost in definitions:
            item = db.scalar(select(Item).where(Item.sku_code == sku))
            if not item:
                item=Item(sku_code=sku,name=name,category=cat,line=line,item_type=typ,uom=uom,standard_cost=cost); db.add(item); db.flush()
            items[sku]=item
        recipes = {s:parts for s,_,parts in ASSEMBLIES}
        recipes.update({s:RECIPES[recipe] for s,_,_,_,recipe,_,_ in FINISHED})
        for parent, parts in recipes.items():
            for comp, qty in parts:
                if not db.scalar(select(BomLine).where(BomLine.parent_item_id==items[parent].id, BomLine.component_item_id==items[comp].id)):
                    db.add(BomLine(parent_item_id=items[parent].id,component_item_id=items[comp].id,qty_per=qty))
        # Intentional shortages make the BOM demo useful; do not overwrite user inventory.
        for idx,(sku,item) in enumerate(items.items()):
            for pidx,plant in enumerate(plants.values()):
                if not db.scalar(select(Inventory).where(Inventory.item_id==item.id,Inventory.plant_id==plant.id)):
                    shortage = sku in ('RM-GAS-LIFT','RM-MOTOR','RM-PRELAM-BOARD')
                    on_hand = (6+pidx*3 if shortage else 90+(idx*17+pidx*31)%180)
                    db.add(Inventory(item_id=item.id,plant_id=plant.id,on_hand=on_hand,allocated=2 if shortage else round(on_hand*0.12,2)))
        weekly, super_sources = superstore_weekly()
        records, dataco_sources = dataco_records()
        source_by_sku = {}
        last_monday = date.today() - timedelta(days=date.today().weekday()) - timedelta(weeks=1)
        # Each observed category is redistributed over demo SKUs, then shifted to recent weeks.
        for idx,(sku,_,_,_,_,category,base) in enumerate(FINISHED):
            rng=random.Random(4700+idx)
            observed=weekly.get(category, {})
            if len(observed) >= 8:
                last=max(observed); start=last-timedelta(weeks=103)
                vals=[observed.get(start+timedelta(weeks=w),0) for w in range(104)]
                mean=sum(vals)/104
                vals=[max(0, round(base*v/mean,2)) for v in vals] if mean else []
                source_by_sku[sku]='Superstore category proxy'
            else:
                vals=[max(1, round(base*(1+0.18*math.sin(2*math.pi*w/52+idx/5)+0.0018*w)+rng.gauss(0,base*0.10),2)) for w in range(104)]
                source_by_sku[sku]='synthetic AFC-mapped'
            existing=set(db.scalars(select(DemandPoint.week_start).where(DemandPoint.sku_code==sku)).all())
            for w,val in enumerate(vals):
                week=last_monday-timedelta(weeks=103-w)
                if week not in existing: db.add(DemandPoint(sku_code=sku,week_start=week,quantity=val))
        def source(name,kind,count,note):
            row=db.scalar(select(DataSource).where(DataSource.name==name))
            if not row: row=DataSource(name=name,kind=kind,row_count=count,note=note); db.add(row)
            else: row.kind=kind; row.row_count=count; row.note=note
        for path,count in super_sources:
            source('Superstore: '+str(path.relative_to(path.parents[2])),'csv',count,'Furniture categories mapped as demand proxies; weeks reindexed to recent dates, not AFC transactions.')
        for path,count in dataco_sources:
            source('DataCo: '+path.name,'csv',count,'Observed late label, quantity, scheduled days and shipping class; AFC BOM, plant and customization are proxy values.')
        synthetic_skus=[s for s,mode in source_by_sku.items() if mode.startswith('synthetic')]
        source('AFC demo demand','synthetic',104*len(synthetic_skus),f'Deterministic synthetic demand for {len(synthetic_skus)} SKUs; remaining mapped from Superstore when usable. Demo values, not AFC sales. Reseeding preserves existing demand points; provenance describes the latest seed input.')
        source('Delay training','csv' if len(records)>=100 and len({r[-1] for r in records})==2 else 'synthetic',len(records) if len(records)>=100 and len({r[-1] for r in records})==2 else 2400,'DataCo proxy records when usable; otherwise deterministic synthetic labeled examples. Not actual AFC delivery outcomes.')
        db.commit()
        print(f'Seed complete: {len(plants)} plants, {len(items)} items, {len(FINISHED)*104} target demand points; Superstore rows={sum(c for _,c in super_sources)}, DataCo rows={len(records)}.')
    except Exception:
        db.rollback(); raise
    finally: db.close()

if __name__ == '__main__': seed()
