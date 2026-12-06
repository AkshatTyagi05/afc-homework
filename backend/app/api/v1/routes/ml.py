from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.db import get_db
from app.schemas import ForecastRequest, ForecastResponse, DelayRequest, DelayResponse
router = APIRouter(prefix='/ml', tags=['TensorFlow intelligence'])

@router.post('/forecast-demand', response_model=ForecastResponse)
def forecast(req: ForecastRequest, db: Session = Depends(get_db)):
    from app.ml.demand_model import forecast as run_forecast
    return run_forecast(db, req.sku_code, req.horizon_weeks, req.include_components)

@router.post('/predict-dispatch-risk', response_model=DelayResponse)
def predict(req: DelayRequest, db: Session = Depends(get_db)):
    from app.ml.delay_model import predict as run_predict
    return run_predict(db, req)
