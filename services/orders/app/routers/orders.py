"""Routes REST du service Commandes (implémentent contracts/openapi/orders.yaml)."""
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from app import db
from app.clients import services
from app.clients.resilience import ServiceUnavailable
from app.repositories import orders_repository as repo
from app.schemas import Order, OrderRequest, OrderSummary, ProductUsage, StatusUpdate
from app.security import require_role
from app.services import delivery, saga

READ_ORDERS = require_role("admin", "analyst", "logistics", "service_account")
CREATE_ORDER = require_role("admin", "service_account")
MANAGE_DELIVERY = require_role("admin", "logistics")

router = APIRouter(prefix="/v1")

Status = Literal["PENDING", "PAID", "PREPARING", "PAYMENT_FAILED", "DELIVERED", "CANCELLED"]


def _load(order_id, with_names=True):
    with db.connect() as conn:
        order = repo.get(conn, order_id)
    if order and with_names:
        # Dégradation gracieuse : si le Catalogue est en panne, on renvoie la commande sans les noms
        try:
            products = services.get_products([i["product_id"] for i in order["items"]])
            for i in order["items"]:
                p = products.get(i["product_id"])
                i["product_name"] = p["name"] if p else None
        except ServiceUnavailable:
            pass
    return order


@router.post("/orders", response_model=Order, status_code=201, dependencies=[Depends(CREATE_ORDER)])
def create_order(body: OrderRequest, response: Response,
                 idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key")):
    try:
        order_id, replayed = saga.create_order(body.customer_id, [i.model_dump() for i in body.items],
                                               str(idempotency_key) if idempotency_key else None)
    except saga.NotFoundError as e:
        raise HTTPException(404, str(e))
    except saga.ConflictError as e:
        raise HTTPException(409, str(e))
    except saga.UnavailableError as e:
        suffix = f" (commande {e.order_id} annulée)" if e.order_id else ""
        raise HTTPException(503, str(e) + suffix)
    if replayed:
        response.status_code = 200
    return _load(order_id, with_names=False)


@router.get("/orders", response_model=List[OrderSummary], dependencies=[Depends(READ_ORDERS)])
def list_orders(status: Optional[Status] = None, limit: int = Query(20, ge=1, le=100), conn=Depends(db.get_conn)):
    return repo.recent(conn, status, limit)


@router.get("/orders/by-product/{product_id}", response_model=ProductUsage, dependencies=[Depends(READ_ORDERS)])
def product_usage(product_id: int, conn=Depends(db.get_conn)):
    """Combien de fois ce produit a-t-il été commandé ? Utilisé par le Catalogue avant une suppression."""
    return {"product_id": product_id, "order_count": repo.product_order_count(conn, product_id)}


@router.get("/orders/{order_id}", response_model=Order, dependencies=[Depends(READ_ORDERS)])
def get_order(order_id: int):
    order = _load(order_id)
    if order is None:
        raise HTTPException(404, f"Commande {order_id} introuvable")
    return order


@router.patch("/orders/{order_id}/status", response_model=Order)
def update_status(order_id: int, body: StatusUpdate, user: dict = Depends(MANAGE_DELIVERY)):
    """Livraison : PAID -> PREPARING -> DELIVERED. Publie « delivery_updated » dans Kafka (topic deliveries)."""
    try:
        delivery.advance(order_id, body.status, user)
    except delivery.NotFoundError as e:
        raise HTTPException(404, str(e))
    except delivery.ConflictError as e:
        raise HTTPException(409, str(e))
    return _load(order_id)
