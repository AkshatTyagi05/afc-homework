from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.db import get_db
from app.services.copilot import answer_question

router = APIRouter(prefix='/ai', tags=['ERP and factory copilot'])

class CopilotRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)

@router.post('/copilot-query')
def query(request: CopilotRequest, db: Session = Depends(get_db)):
    return answer_question(db, request.query)
