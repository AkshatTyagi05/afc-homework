from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db import get_db
from app.db.models import DataSource, Item, Plant
from app.schemas import SkuListResponse, BomNode
from app.services.bom_engine import bom_tree

router = APIRouter(prefix='/catalog', tags=['catalog'])

@router.get('/skus', response_model=SkuListResponse)
def skus(db: Session = Depends(get_db)):
    plants = db.scalars(select(Plant).order_by(Plant.code)).all()
    items = db.scalars(select(Item).where(Item.item_type == 'finished').order_by(Item.sku_code)).all()
    sources = db.scalars(select(DataSource)).all()
    return {'plants': [{'code': p.code, 'name': p.name, 'city': p.city} for p in plants],
            'skus': [{'sku_code': i.sku_code, 'name': i.name, 'category': i.category, 'line': i.line, 'uom': i.uom, 'item_type': i.item_type} for i in items],
            'data_mode': '; '.join(f'{s.name}: {s.kind}' for s in sources) or 'No seed data; run seed.py'}

@router.get('/skus/{sku_code}/bom', response_model=BomNode)
def get_bom(sku_code: str, db: Session = Depends(get_db)):
    return bom_tree(db, sku_code)
