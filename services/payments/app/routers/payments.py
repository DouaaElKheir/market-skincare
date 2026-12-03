"""Routes REST du service Paiement (implémentent contracts/openapi/payments.yaml)."""
from fastapi import APIRouter, Depends, HTTPException, Response

from app import config
from app.db import get_conn
from app.repositories import payments_repository as repo
from app.schemas import Payment, PaymentRequest, Summary
from app.security import require_role

PAY = require_role("admin", "service_account")                  # seul le service Commandes encaisse
READ_PAYMENT = require_role("admin", "analyst", "service_account")
READ_SUMMARY = require_role("admin", "catalog_manager", "analyst", "logistics")

router = APIRouter(prefix="/v1")


@router.post("/payments", response_model=Payment, status_code=201, dependencies=[Depends(PAY)])
def pay(body: PaymentRequest, response: Response, conn=Depends(get_conn)):
    try:
        payment, replayed = repo.pay(conn, body.order_id, body.amount_cents, config.MAX_AMOUNT_CENTS)
    except repo.AmountMismatch as e:
        raise HTTPException(409, str(e))
    if replayed:
        response.status_code = 200
    return payment


@router.get("/payments/summary", response_model=Summary, dependencies=[Depends(READ_SUMMARY)])
def summary(conn=Depends(get_conn)):
    return repo.summary(conn)


@router.get("/payments/{order_id}", response_model=Payment, dependencies=[Depends(READ_PAYMENT)])
def get_payment(order_id: int, conn=Depends(get_conn)):
    payment = repo.get(conn, order_id, config.MAX_AMOUNT_CENTS)
    if payment is None:
        raise HTTPException(404, f"Aucun paiement pour la commande {order_id}")
    return payment
