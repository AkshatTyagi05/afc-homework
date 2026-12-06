from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.db import Base, engine
from app.errors import ApiError
from app.api.v1.routes import catalog, orders, ml, erp, enterprise_mrp, ml_enterprise, enterprise_erp, copilot

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield

app = FastAPI(title='SmartBOM & Order-to-Dispatch Copilot', version='1.0.0', lifespan=lifespan,
              description='Local illustrative demo. Data and mock NetSuite payloads are not AFC production data.')
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=['*'], allow_headers=['*'])

@app.exception_handler(ApiError)
async def api_error(request: Request, exc: ApiError):
    return JSONResponse(status_code=exc.status, content=jsonable_encoder({'error': {'code': exc.code, 'message': exc.message, 'details': exc.details}}))

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Build a human-readable message such as "quantity: Input should be less than or equal to 500".
    issues = exc.errors()
    summary = '; '.join(f"{'.'.join(str(part) for part in issue.get('loc', ())[1:]) or 'input'}: {issue.get('msg', 'invalid')}" for issue in issues[:3])
    message = f'Request validation failed. {summary}' if summary else 'Request validation failed.'
    return JSONResponse(status_code=422, content=jsonable_encoder({'error': {'code': 'validation_error', 'message': message, 'details': {'issues': issues}}}))

@app.get('/health', tags=['health'])
def health():
    return {'status': 'ok', 'mock_netsuite': settings.mock_netsuite, 'live_calls_enabled': False,
            'models': {'demand': settings.demand_model_path.exists(), 'delay': settings.delay_model_path.exists()}}

for router in (catalog.router, orders.router, ml.router, erp.router, enterprise_mrp.router, ml_enterprise.router, enterprise_erp.router, copilot.router):
    app.include_router(router, prefix='/api/v1')
