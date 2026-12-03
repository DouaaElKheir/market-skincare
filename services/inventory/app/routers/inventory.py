"""Routes REST du service Stock (implémentent contracts/openapi/inventory.yaml)."""
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app import config
from app.db import get_conn
from app.repositories import inventory_repository as repo
from app.schemas import Reservation, ReservationRequest, Stock, StockUpdate, Warehouse

router = APIRouter(prefix="/v1")


@router.get("/inventory/low-stock", response_model=List[Stock])
def low_stock(limit: int = Query(20, ge=1, le=100), conn=Depends(get_conn)):
    return repo.low_stock(conn, limit)


@router.get("/inventory/{product_id}", response_model=Stock)
def get_stock(product_id: int, conn=Depends(get_conn)):
    row = repo.get_stock(conn, product_id)
    if row is None:
        raise HTTPException(404, f"Produit {product_id} absent du stock")
    return row


@router.put("/inventory/{product_id}", response_model=Stock)
def update_stock(product_id: int, body: StockUpdate, conn=Depends(get_conn)):
    try:
        return repo.set_quantity(conn, product_id, body.quantity)
    except repo.NotFound:
        raise HTTPException(404, f"Produit {product_id} absent du stock")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))


@router.get("/warehouses", response_model=List[Warehouse])
def list_warehouses(conn=Depends(get_conn)):
    return repo.warehouses(conn, config.LOW_STOCK_ALERT)


@router.post("/reservations", response_model=Reservation, status_code=201)
def reserve(body: ReservationRequest, response: Response, conn=Depends(get_conn)):
    try:
        resa, replayed = repo.reserve(conn, body.order_id, [i.model_dump() for i in body.items])
    except repo.NotFound as e:
        raise HTTPException(404, f"Produit {e} absent du stock")
    except repo.InsufficientStock as e:
        raise HTTPException(409, str(e))
    if replayed:
        response.status_code = 200
    return resa


@router.post("/reservations/{order_id}/confirm", response_model=Reservation)
def confirm(order_id: int, conn=Depends(get_conn)):
    try:
        return repo.confirm(conn, order_id)
    except repo.NotFound:
        raise HTTPException(404, f"Aucune réservation pour la commande {order_id}")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))


@router.post("/reservations/{order_id}/release", response_model=Reservation)
def release(order_id: int, conn=Depends(get_conn)):
    try:
        return repo.release(conn, order_id)
    except repo.NotFound:
        raise HTTPException(404, f"Aucune réservation pour la commande {order_id}")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))
