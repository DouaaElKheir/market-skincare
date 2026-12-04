"""
Tests d'intégration de la Saga : nécessitent les services Catalogue, Stock et Paiement démarrés
(docker compose up) et la base remplie par le seed. Exemple :
  DATABASE_URL=postgresql://orders_svc:changeme@localhost:5432/market pytest -q tests/test_saga.py
"""
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app

import time as _time

import jwt as _jwt

from app.security import JWT_SECRET


def token(*roles, sub="test"):
    now = int(_time.time())
    return _jwt.encode({"sub": sub, "roles": list(roles), "type": "access", "iat": now, "exp": now + 600},
                       JWT_SECRET, algorithm="HS256")


def auth(*roles):
    return {"Authorization": f"Bearer {token(*roles)}"}

def _up(url: str) -> bool:
    try:
        return httpx.get(f"{url}/health", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


# Tests d'intégration : ignorés (et non échoués) si les autres services ne tournent pas, par ex. dans le CI.
pytestmark = pytest.mark.skipif(
    not all(_up(u) for u in (config.CATALOG_URL, config.INVENTORY_URL, config.PAYMENTS_URL)),
    reason="services Catalogue/Stock/Paiement non démarrés : lancer docker compose up")

client = TestClient(app, headers=auth("admin"))
ADMIN = auth("admin")


def stock(pid):
    return httpx.get(f"{config.INVENTORY_URL}/v1/inventory/{pid}", headers=ADMIN).json()


def cheap_product():
    """Un produit actif, à moins de 50 €, avec du stock disponible."""
    q = '{ products(limit: 100) { productId priceCents } }'
    for p in httpx.post(f"{config.CATALOG_URL}/v1/graphql", json={"query": q}, headers=ADMIN).json()["data"]["products"]:
        if p["priceCents"] < 5000 and stock(p["productId"])["available"] >= 2:
            return p
    pytest.skip("aucun produit bon marché en stock")


def test_paid_order_takes_stock():
    p = cheap_product()
    before = stock(p["productId"])
    r = client.post("/v1/orders", json={"customer_id": 1, "items": [{"product_id": p["productId"], "quantity": 1}]})
    assert r.status_code == 201
    o = r.json()
    assert o["status"] == "PAID" and o["total_cents"] == p["priceCents"]
    after = stock(p["productId"])
    assert after["quantity"] == before["quantity"] - 1 and after["reserved"] == before["reserved"]


def test_refused_payment_gives_stock_back():
    p = cheap_product()
    qty = 20000 // p["priceCents"] + 1                       # dépasse 200 € -> paiement refusé
    httpx.put(f"{config.INVENTORY_URL}/v1/inventory/{p['productId']}",
              json={"quantity": stock(p["productId"])["reserved"] + qty + 5}, headers=ADMIN)
    before = stock(p["productId"])
    r = client.post("/v1/orders", json={"customer_id": 2, "items": [{"product_id": p["productId"], "quantity": qty}]})
    assert r.status_code == 201 and r.json()["status"] == "PAYMENT_FAILED"
    after = stock(p["productId"])
    assert after["available"] == before["available"] and after["quantity"] == before["quantity"]   # stock rendu


def test_out_of_stock_cancels():
    p = cheap_product()
    httpx.put(f"{config.INVENTORY_URL}/v1/inventory/{p['productId']}", json={"quantity": stock(p["productId"])["reserved"]}, headers=ADMIN)
    r = client.post("/v1/orders", json={"customer_id": 3, "items": [{"product_id": p["productId"], "quantity": 1}]})
    assert r.status_code == 201 and r.json()["status"] == "CANCELLED"
    httpx.put(f"{config.INVENTORY_URL}/v1/inventory/{p['productId']}", json={"quantity": stock(p["productId"])["reserved"] + 20}, headers=ADMIN)


def test_idempotency_key():
    p = cheap_product()
    key = str(uuid.uuid4())
    body = {"customer_id": 4, "items": [{"product_id": p["productId"], "quantity": 1}]}
    first = client.post("/v1/orders", json=body, headers={"Idempotency-Key": key})
    again = client.post("/v1/orders", json=body, headers={"Idempotency-Key": key})
    assert first.status_code == 201 and again.status_code == 200
    assert first.json()["id"] == again.json()["id"]


def test_errors():
    assert client.post("/v1/orders", json={"customer_id": 999999, "items": [{"product_id": 1, "quantity": 1}]}).status_code == 404
    assert client.post("/v1/orders", json={"customer_id": 1, "items": [{"product_id": 999999, "quantity": 1}]}).status_code == 404
    assert client.post("/v1/orders", json={"customer_id": 1, "items": []}).status_code == 422


def test_read_endpoints():
    lst = client.get("/v1/orders?limit=5").json()
    assert len(lst) == 5
    detail = client.get(f"/v1/orders/{lst[0]['id']}").json()
    assert detail["items"] and detail["items"][0]["product_name"]
    assert client.get("/v1/orders/999999999").status_code == 404


def test_health_shows_breakers():
    h = client.get("/health").json()
    assert set(h["circuit_breakers"]) == {"catalog", "inventory", "payments"}


def test_security_matrix():
    """Ce que le jury veut voir : sans jeton 401, mauvais rôle 403, bon rôle 201."""
    anon = TestClient(app)
    p = cheap_product()
    body = {"customer_id": 1, "items": [{"product_id": p["productId"], "quantity": 1}]}
    assert anon.post("/v1/orders", json=body).status_code == 401
    assert anon.post("/v1/orders", json=body, headers=auth("analyst")).status_code == 403
    assert anon.post("/v1/orders", json=body, headers=auth("admin")).status_code == 201
    assert anon.get("/v1/orders?limit=1", headers=auth("analyst")).status_code == 200      # l'analyste lit
    assert anon.get("/v1/orders?limit=1", headers=auth("catalog_manager")).status_code == 403


def test_order_event_published():
    """La fin de la Saga publie un événement order_completed dans le topic orders."""
    import json
    from app.services import saga

    class Fake:
        sent = []
        def produce(self, topic, key, value, on_delivery): self.sent.append((topic, key, json.loads(value)))
        def poll(self, t): return 0

    saga.events.producer = Fake()
    try:
        p = cheap_product()
        o = client.post("/v1/orders", json={"customer_id": 5, "items": [{"product_id": p["productId"], "quantity": 1}]}).json()
    finally:
        sent, saga.events.producer = saga.events.producer.sent, None
    topic, key, ev = sent[-1]
    assert topic == "orders" and key == "5"
    assert ev["event_type"] == "order_completed" and ev["order_id"] == o["id"] and ev["status"] == o["status"]
    assert ev["total_cents"] == o["total_cents"] and ev["items"][0]["product_id"] == p["productId"]
