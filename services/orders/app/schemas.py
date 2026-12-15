"""Modèles Pydantic : copie fidèle du contrat contracts/openapi/orders.yaml."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class OrderRequestItem(BaseModel):
    product_id: int = Field(ge=1)
    quantity: int = Field(ge=1, le=20)


class OrderRequest(BaseModel):
    customer_id: int = Field(ge=1)
    items: List[OrderRequestItem] = Field(min_length=1)


class OrderItem(BaseModel):
    product_id: int
    product_name: Optional[str] = None
    quantity: int
    unit_price_cents: int


class Order(BaseModel):
    id: int
    customer_id: int
    customer_name: str
    status: str
    total_cents: int
    created_at: datetime
    items: List[OrderItem]


class StatusUpdate(BaseModel):
    status: Literal["PREPARING", "DELIVERED"]


class ProductUsage(BaseModel):
    product_id: int
    order_count: int


class OrderSummary(BaseModel):
    id: int
    customer_name: str
    status: str
    total_cents: int
    created_at: datetime
