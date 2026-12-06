from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.db import get_db
from app.schemas import SimulateBomRequest, SimulateBomResponse
from app.services.bom_engine import explode
router = APIRouter(prefix='/orders', tags=['orders'])

@router.post('/simulate-bom', response_model=SimulateBomResponse)
def simulate(req: SimulateBomRequest, db: Session = Depends(get_db)):
    root, plant, lines = explode(db, req.sku_code, req.quantity, req.plant_code)
    deficit_count = len({line['sku_code'] for line in lines if line['deficit'] > 0})
    return {'sku_code': root.sku_code, 'sku_name': root.name, 'quantity': req.quantity,
            'plant_code': plant.code, 'plant_name': plant.name, 'target_delivery_date': req.target_delivery_date,
            'lines': lines, 'deficit_count': deficit_count, 'has_deficit': bool(deficit_count)}
