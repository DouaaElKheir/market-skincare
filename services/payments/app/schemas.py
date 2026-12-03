"""Modèles Pydantic : copie fidèle du contrat contracts/openapi/payments.yaml."""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class PaymentRequest(BaseModel):
    order_id: int = Field(ge=1)
    amount_cents: int = Field(ge=1)


class Payment(BaseModel):
    id: int
    order_id: int
    amount_cents: int
    status: Literal["ACCEPTED", "REFUSED"]
    reason: Optional[str] = None
    created_at: datetime


class Summary(BaseModel):
    accepted: int
    refused: int
    revenue_cents: int
    failure_rate_pct: float
