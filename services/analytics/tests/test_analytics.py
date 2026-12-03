"""
Tests du service Analytics sur un VRAI PostgreSQL (schéma analytics). Exemple :
  DATABASE_URL=postgresql://analytics_svc:changeme@localhost:5432/market pytest -q
"""
import os
import time

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import JWT_SECRET


def auth(*roles):
    now = int(time.time())
    tok = jwt.encode({"sub": "t", "roles": list(roles), "type": "access", "iat": now, "exp": now + 600}, JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {tok}"}


client = TestClient(app, headers=auth("analyst"))


@pytest.fixture(autouse=True)
def data():
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("TRUNCATE analytics.kpi_window, analytics.clicks_window, analytics.abandoned_carts, analytics.alerts")
        conn.execute("""INSERT INTO analytics.kpi_window VALUES
            (now() - interval '60 s', now() - interval '30 s', 10, 7, 2, 1, 70000, now() - interval '3 s'),
            (now() - interval '30 s', now(), 5, 5, 0, 0, 25000, now() - interval '3 s')""")
        conn.execute("""INSERT INTO analytics.clicks_window VALUES (now() - interval '30 s', now(), 100, 30, 18, now())""")
        conn.execute("""INSERT INTO analytics.abandoned_carts VALUES ('s1', 1, 12000, now() - interval '5 min', now() - interval '3 min')""")
        conn.execute("""INSERT INTO analytics.alerts (alert_key, type, severity, message, event_time, created_at)
                        VALUES ('STOCK_LOW:7:x', 'STOCK_LOW', 'warning', 'Rupture imminente', now() - interval '4 s', now())""")


def test_summary():
    s = client.get("/v1/dashboard/summary").json()
    assert (s["orders_total"], s["orders_paid"], s["revenue_cents"]) == (15, 12, 95000)
    assert s["avg_basket_cents"] == 95000 // 12
    assert 0 <= s["freshness_seconds"] < 60                 # données fraîches (< 60 s)


def test_funnel_and_alerts():
    f = client.get("/v1/dashboard/funnel").json()
    assert (f["views"], f["add_to_cart"], f["checkouts"], f["abandoned_carts"]) == (100, 30, 18, 1)
    a = client.get("/v1/alerts?type=STOCK_LOW").json()
    assert a[0]["type"] == "STOCK_LOW" and 3 <= a[0]["detection_delay_seconds"] <= 6


def test_orders_per_hour():
    hours = client.get("/v1/dashboard/orders-per-hour").json()
    assert sum(h["orders"] for h in hours) == 15 and hours[0]["hour"].endswith("h")


def test_security():
    anon = TestClient(app)
    assert anon.get("/v1/dashboard/summary").status_code == 401
    assert anon.get("/v1/dashboard/summary", headers=auth("service_account")).status_code == 403
    assert anon.get("/v1/alerts", headers=auth("logistics")).status_code == 200


def test_freshness_metric():
    body = TestClient(app).get("/metrics").text
    line = [l for l in body.splitlines() if l.startswith("dashboard_data_freshness_seconds")][0]
    assert 0 <= float(line.split()[-1]) < 60
