from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.auth import get_current_user
from app.models.models import User
from app.services.ai import ask_claude

router = APIRouter(prefix="/ai", tags=["ai"])

class AIRequest(BaseModel):
    prompt: str
    system: Optional[str] = "You are a helpful assistant."

class AIResponse(BaseModel):
    response: str

@router.post("/ask", response_model=AIResponse)
def ask(data: AIRequest, user: User = Depends(get_current_user)):
    try:
        text = ask_claude(data.prompt, data.system)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI error: {e}")
    return {"response": text}