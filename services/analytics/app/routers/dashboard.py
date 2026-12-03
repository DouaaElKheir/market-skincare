"""Routes du service Analytics (implémentent contracts/openapi/analytics.yaml). Lecture seule."""
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.db import get_conn
from app.security import require_role

router = APIRouter(prefix="/v1")
READ_DASHBOARD = require_role("admin", "catalog_manager", "analyst", "logistics")   # matrice : GET /v1/dashboard/summary


class Summary(BaseModel):
    orders_total: int
    orders_paid: int
    orders_failed: int
    orders_cancelled: int
    revenue_cents: int
    avg_basket_cents: int
    freshness_seconds: Optional[float]


class HourCount(BaseModel):
    hour: str
    orders: int


class Funnel(BaseModel):
    views: int
    add_to_cart: int
    checkouts: int
    abandoned_carts: int


class Alert(BaseModel):
    id: int
    type: str
    severity: str
    message: str
    event_time: datetime
    created_at: datetime
    detection_delay_seconds: float


# « Aujourd'hui » = depuis minuit, heure de Paris
TODAY = "date_trunc('day', now() AT TIME ZONE 'Europe/Paris') AT TIME ZONE 'Europe/Paris'"


@router.get("/dashboard/summary", response_model=Summary, dependencies=[Depends(READ_DASHBOARD)])
def summary(conn=Depends(get_conn)):
    row = conn.execute(f"""
        SELECT COALESCE(SUM(orders_total), 0)::int AS orders_total, COALESCE(SUM(orders_paid), 0)::int AS orders_paid,
               COALESCE(SUM(orders_failed), 0)::int AS orders_failed, COALESCE(SUM(orders_cancelled), 0)::int AS orders_cancelled,
               COALESCE(SUM(revenue_cents), 0)::bigint AS revenue_cents,
               EXTRACT(EPOCH FROM now() - MAX(updated_at))::float AS freshness_seconds
        FROM analytics.kpi_window WHERE window_start >= {TODAY}""").fetchone()
    row["avg_basket_cents"] = row["revenue_cents"] // row["orders_paid"] if row["orders_paid"] else 0
    return row


@router.get("/dashboard/orders-per-hour", response_model=List[HourCount], dependencies=[Depends(READ_DASHBOARD)])
def orders_per_hour(conn=Depends(get_conn)):
    return conn.execute(f"""
        SELECT to_char(date_trunc('hour', window_start AT TIME ZONE 'Europe/Paris'), 'HH24"h"') AS hour,
               SUM(orders_total)::int AS orders
        FROM analytics.kpi_window WHERE window_start >= {TODAY}
        GROUP BY 1 ORDER BY 1""").fetchall()


@router.get("/dashboard/funnel", response_model=Funnel, dependencies=[Depends(READ_DASHBOARD)])
def funnel(conn=Depends(get_conn)):
    return conn.execute("""
        SELECT COALESCE(SUM(views), 0)::int AS views, COALESCE(SUM(add_to_cart), 0)::int AS add_to_cart,
               COALESCE(SUM(checkouts), 0)::int AS checkouts,
               (SELECT COUNT(*) FROM analytics.abandoned_carts WHERE session_end >= now() - interval '15 minutes')::int AS abandoned_carts
        FROM analytics.clicks_window WHERE window_start >= now() - interval '15 minutes'""").fetchone()


AlertType = Literal["STOCK_LOW", "ORDER_PEAK", "PAYMENT_FAILURE_SPIKE", "ABANDONED_CART"]


@router.get("/alerts", response_model=List[Alert], dependencies=[Depends(READ_DASHBOARD)])
def alerts(limit: int = Query(20, ge=1, le=100), type: Optional[AlertType] = None, conn=Depends(get_conn)):
    where, params = "", []
    if type:
        where, params = "WHERE type = %s", [type]
    return conn.execute(f"""
        SELECT id, type, severity, message, event_time, created_at,
               EXTRACT(EPOCH FROM created_at - event_time)::float AS detection_delay_seconds
        FROM analytics.alerts {where} ORDER BY created_at DESC LIMIT %s""", (*params, limit)).fetchall()
