"""Route du mode chaos (contracts/openapi/inventory.yaml : /v1/inventory/chaos)."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import chaos
from app.security import require_role

router = APIRouter(prefix="/v1")
READ_CHAOS = require_role("admin", "analyst")
RUN_CHAOS = require_role("admin")


class ChaosRequest(BaseModel):
    mode: Literal["latency", "errors", "off"]
    duration_s: int = Field(120, ge=10, le=300)


class ChaosState(BaseModel):
    active: bool
    mode: Optional[str] = None
    by: Optional[str] = None
    remaining_s: Optional[int] = None
    latency_s: float = chaos.LATENCY_S


def _out():
    s = chaos.current()
    return ChaosState(active=bool(s), **({k: s[k] for k in ("mode", "by", "remaining_s")} if s else {}))


@router.get("/inventory/chaos", response_model=ChaosState, dependencies=[Depends(READ_CHAOS)])
def get_chaos():
    return _out()


@router.post("/inventory/chaos", response_model=ChaosState)
def set_chaos(body: ChaosRequest, user: dict = Depends(RUN_CHAOS)):
    if body.mode == "off":
        chaos.stop(user["sub"])
    else:
        chaos.start(body.mode, body.duration_s, user["sub"])
    return _out()
