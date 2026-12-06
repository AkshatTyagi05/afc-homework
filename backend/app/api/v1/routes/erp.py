from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db import get_db
from app.db.models import SyncLog
from app.schemas import SyncOrderRequest, SyncOrderResponse, SyncLogList
from app.services.bom_engine import get_item, get_plant
from app.services.netsuite_connector import sync_order, log_view
from app.errors import ApiError
router = APIRouter(prefix='/erp/netsuite', tags=['NetSuite mock'])

@router.post('/sync-order', response_model=SyncOrderResponse)
def sync(req: SyncOrderRequest, db: Session = Depends(get_db)):
    item = get_item(db, req.sku_code)
    if item.item_type != 'finished':
        raise ApiError(422, 'not_a_finished_sku', 'Only finished items can be synced as orders.')
    plant = get_plant(db, req.plant_code)
    row = sync_order(db, item, plant, req.quantity, req.customer_name, req.target_delivery_date,
                     req.shipping_mode, req.idempotency_key, req.force_error, req.retry)
    view = log_view(row)
    return {'sync_id': row.id, 'status': row.status, 'attempt': row.attempt, 'idempotency_key': row.idempotency_key,
            'entities': view['entity_types'], 'local_order': view['local_order'], 'netsuite_payload': view['netsuite_payload'],
            'response': view['response'], 'diff': view['diff'], 'error': row.error_message or None}

@router.get('/sync-logs', response_model=SyncLogList)
def logs(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(SyncLog).order_by(SyncLog.id.desc()).limit(limit)).all()
    return {'logs': [log_view(row) for row in rows]}
