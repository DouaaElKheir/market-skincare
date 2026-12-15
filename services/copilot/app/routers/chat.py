"""Routes du Copilote (implémentent contracts/openapi/copilot.yaml)."""
import threading
import time
from collections import defaultdict, deque
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import agent, config
from app.llm import OpenAICompatLLM
from app.security import current_user, require_role
from app.tools import Ctx, tools_for

router = APIRouter(prefix="/v1/copilot")
USE_COPILOT = require_role("admin", "analyst", "logistics")      # matrice : POST /v1/copilot/chat

_llm = OpenAICompatLLM()
_hits = defaultdict(deque)
_lock = threading.Lock()


def get_llm():
    return _llm


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=1500)


class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=config.MAX_QUESTION_CHARS)
    history: List[Turn] = Field(default_factory=list, max_length=config.MAX_HISTORY_TURNS)


class ToolUse(BaseModel):
    name: str
    args: dict
    ok: bool


class Proposal(BaseModel):
    type: str                        # restock
    product_id: int
    produit: str
    stock_actuel: int
    disponible: int
    seuil: int
    ajout: int
    nouveau_stock: int


class ChatResponse(BaseModel):
    answer: str
    mode: str                        # llm | secours
    model: Optional[str] = None
    tools: List[ToolUse]
    actions: List[Proposal] = []     # propositions à valider par l'utilisateur (le Copilote n'exécute rien)
    notice: Optional[str] = None


def _rate_limit(user: str):
    """10 questions par minute et par utilisateur : protège le quota gratuit du modèle."""
    now = time.monotonic()
    with _lock:
        q = _hits[user]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= config.RATE_LIMIT_PER_MIN:
            raise HTTPException(429, "Trop de questions : attendez une minute.")
        q.append(now)


def _bearer(request: Request) -> str:
    return request.headers.get("authorization", "")[7:]


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, request: Request, user: dict = Depends(USE_COPILOT), llm=Depends(get_llm)):
    _rate_limit(user["sub"])
    ctx = Ctx(token=_bearer(request), user=user["sub"], roles=list(user.get("roles", [])))
    return agent.answer(body.question, [t.model_dump() for t in body.history], ctx, llm)


@router.get("/status")
def status(user: dict = Depends(current_user), llm=Depends(get_llm)):
    """État du Copilote (sans jamais montrer la clé) : fournisseur, modèle, circuit, outils permis à cet utilisateur."""
    return {"model": llm.model, "provider_configured": llm.configured, "circuit": llm.state,
            "tools": [t.name for t in tools_for(user.get("roles", []))]}
