"""Routes REST du service Stock (implémentent contracts/openapi/inventory.yaml)."""
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response

from app import config
from app.db import get_conn
from app.events import EventPublisher
from app.repositories import inventory_repository as repo
from app.schemas import Reservation, ReservationRequest, Stock, StockCreate, StockUpdate, Warehouse
from app.security import require_role

# Matrice des droits (qui peut appeler quoi)
READ_STOCK = require_role("admin", "catalog_manager", "analyst", "logistics", "service_account")
READ_WAREHOUSES = require_role("admin", "analyst", "logistics")
WRITE_STOCK = require_role("admin", "logistics", "service_account")
RESERVATIONS = require_role("admin", "service_account")       # seul le service Commandes réserve
MANAGE_STOCK_LINES = require_role("admin", "service_account")  # créer/supprimer une ligne : le service Catalogue

router = APIRouter(prefix="/v1")
events = EventPublisher("inventory")


def _publish_stock(rows, change, order_id=None):
    """Un événement « stock_changed » par produit touché (topic stock, clé = entrepôt).
    Exécuté en tâche de fond, APRÈS la réponse et la validation (COMMIT) de la transaction."""
    for r in rows:
        events.publish("stock", key=r["warehouse_id"], event_type="stock_changed", payload={
            "change": change, "order_id": order_id, "product_id": r["product_id"],
            "warehouse_id": r["warehouse_id"], "quantity": r["quantity"], "reserved": r["reserved"],
            "available": r["available"], "reorder_level": r["reorder_level"]})


def _rows(conn, product_ids):
    return [repo.get_stock(conn, pid) for pid in product_ids]


@router.get("/inventory/low-stock", response_model=List[Stock], dependencies=[Depends(READ_STOCK)])
def low_stock(limit: int = Query(20, ge=1, le=100), conn=Depends(get_conn)):
    return repo.low_stock(conn, limit)


@router.get("/inventory/{product_id}", response_model=Stock, dependencies=[Depends(READ_STOCK)])
def get_stock(product_id: int, conn=Depends(get_conn)):
    row = repo.get_stock(conn, product_id)
    if row is None:
        raise HTTPException(404, f"Produit {product_id} absent du stock")
    return row


@router.post("/inventory", response_model=Stock, status_code=201, dependencies=[Depends(MANAGE_STOCK_LINES)])
def create_stock(body: StockCreate, response: Response, conn=Depends(get_conn)):
    try:
        row, existed = repo.create_stock(conn, body.product_id, body.quantity, body.warehouse_id, body.reorder_level)
    except repo.WarehouseNotFound as e:
        raise HTTPException(404, f"Entrepôt introuvable : {e}")
    if existed:                                    # idempotence : requête rejouée
        response.status_code = 200
    return row


@router.delete("/inventory/{product_id}", status_code=204, dependencies=[Depends(MANAGE_STOCK_LINES)])
def delete_stock(product_id: int, conn=Depends(get_conn)):
    try:
        repo.delete_stock(conn, product_id)
    except repo.NotFound:
        raise HTTPException(404, f"Produit {product_id} absent du stock")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))
    return Response(status_code=204)


@router.put("/inventory/{product_id}", response_model=Stock, dependencies=[Depends(WRITE_STOCK)])
def update_stock(product_id: int, body: StockUpdate, background: BackgroundTasks, conn=Depends(get_conn)):
    try:
        row = repo.set_quantity(conn, product_id, body.quantity)
        background.add_task(_publish_stock, [row], "ADJUSTED")
        return row
    except repo.NotFound:
        raise HTTPException(404, f"Produit {product_id} absent du stock")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))


@router.get("/warehouses", response_model=List[Warehouse], dependencies=[Depends(READ_WAREHOUSES)])
def list_warehouses(conn=Depends(get_conn)):
    return repo.warehouses(conn, config.LOW_STOCK_ALERT)


@router.post("/reservations", response_model=Reservation, status_code=201, dependencies=[Depends(RESERVATIONS)])
def reserve(body: ReservationRequest, response: Response, background: BackgroundTasks, conn=Depends(get_conn)):
    try:
        resa, replayed = repo.reserve(conn, body.order_id, [i.model_dump() for i in body.items])
    except repo.NotFound as e:
        raise HTTPException(404, f"Produit {e} absent du stock")
    except repo.InsufficientStock as e:
        raise HTTPException(409, str(e))
    if replayed:
        response.status_code = 200
    else:
        background.add_task(_publish_stock, _rows(conn, [i["product_id"] for i in resa["items"]]), "RESERVED", body.order_id)
    return resa


@router.post("/reservations/{order_id}/confirm", response_model=Reservation, dependencies=[Depends(RESERVATIONS)])
def confirm(order_id: int, background: BackgroundTasks, conn=Depends(get_conn)):
    try:
        resa = repo.confirm(conn, order_id)
        background.add_task(_publish_stock, _rows(conn, [i["product_id"] for i in resa["items"]]), "CONFIRMED", order_id)
        return resa
    except repo.NotFound:
        raise HTTPException(404, f"Aucune réservation pour la commande {order_id}")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))


@router.post("/reservations/{order_id}/release", response_model=Reservation, dependencies=[Depends(RESERVATIONS)])
def release(order_id: int, background: BackgroundTasks, conn=Depends(get_conn)):
    try:
        resa = repo.release(conn, order_id)
        background.add_task(_publish_stock, _rows(conn, [i["product_id"] for i in resa["items"]]), "RELEASED", order_id)
        return resa
    except repo.NotFound:
        raise HTTPException(404, f"Aucune réservation pour la commande {order_id}")
    except repo.InvalidState as e:
        raise HTTPException(409, str(e))
