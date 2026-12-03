"""Modèles Pydantic : ce que l'API reçoit et renvoie (copie fidèle du contrat OpenAPI)."""
from typing import List, Literal

from pydantic import BaseModel, Field


class Stock(BaseModel):
    product_id: int
    warehouse_id: int
    quantity: int
    reserved: int
    available: int
    reorder_level: int
    low_stock: bool


class StockUpdate(BaseModel):
    quantity: int = Field(ge=0)


class Warehouse(BaseModel):
    id: int
    name: str
    capacity_units: int
    stored_units: int
    fill_rate: float
    status: Literal["normal", "saturation_proche"]


class ReservationItem(BaseModel):
    product_id: int = Field(ge=1)
    quantity: int = Field(ge=1)


class ReservationRequest(BaseModel):
    order_id: int = Field(ge=1)
    items: List[ReservationItem] = Field(min_length=1)


class Reservation(BaseModel):
    order_id: int
    status: Literal["RESERVED", "CONFIRMED", "RELEASED"]
    items: List[ReservationItem]
