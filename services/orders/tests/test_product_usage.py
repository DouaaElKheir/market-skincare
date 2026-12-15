"""
Tests de GET /v1/orders/by-product/{id} (utilisé par le Catalogue avant de supprimer un produit).
Besoin : la base seedée seulement (pas les autres services). Exemple :
  DATABASE_URL=postgresql://orders_svc:changeme@localhost:5432/market pytest -q tests/test_product_usage.py
"""
import time as _time

import jwt as _jwt
from fastapi.testclient import TestClient

from app.main import app
from app.security import JWT_SECRET


def auth(*roles):
    now = int(_time.time())
    t = _jwt.encode({"sub": "test", "roles": list(roles), "type": "access", "iat": now, "exp": now + 600},
                    JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {t}"}


client = TestClient(app, headers=auth("admin"))


def test_unordered_product_counts_zero():
    r = client.get("/v1/orders/by-product/9999999")
    assert r.status_code == 200 and r.json() == {"product_id": 9999999, "order_count": 0}


def test_ordered_product_counts_at_least_one():
    latest = client.get("/v1/orders?limit=1").json()[0]
    pid = client.get(f"/v1/orders/{latest['id']}").json()["items"][0]["product_id"]
    assert client.get(f"/v1/orders/by-product/{pid}").json()["order_count"] >= 1


def test_security():
    assert TestClient(app).get("/v1/orders/by-product/1").status_code == 401
    assert client.get("/v1/orders/by-product/1", headers=auth("catalog_manager")).status_code == 403
    assert client.get("/v1/orders/by-product/1", headers=auth("service_account")).status_code == 200
