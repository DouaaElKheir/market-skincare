"""
Tests du service Stock sur un VRAI PostgreSQL (schéma + seed chargés).
Lancer avec DATABASE_URL pointant vers la base de test, ex. :
  DATABASE_URL=postgresql://inventory_svc:changeme@localhost:5432/market pytest -q
"""
import os
import random

import pytest
from fastapi.testclient import TestClient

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

client = TestClient(app, headers=auth("admin"))


@pytest.fixture
def order_id():
    return random.randint(10_000_000, 99_999_999)   # numéro de commande unique par test


def available(pid):
    return client.get(f"/v1/inventory/{pid}").json()["available"]


def ensure_stock(pid, qty):
    current = client.get(f"/v1/inventory/{pid}").json()
    if current["quantity"] < current["reserved"] + qty:
        client.put(f"/v1/inventory/{pid}", json={"quantity": current["reserved"] + qty})


def test_health():
    assert client.get("/health").json()["status"] == "ok"


def test_get_stock_and_404():
    r = client.get("/v1/inventory/1")
    assert r.status_code == 200 and r.json()["available"] == r.json()["quantity"] - r.json()["reserved"]
    assert client.get("/v1/inventory/999999").status_code == 404


def test_create_and_delete_stock_line():
    pid = random.randint(5_000_000, 5_999_999)               # produit de test : n'existe pas dans le seed
    r = client.post("/v1/inventory", json={"product_id": pid, "quantity": 30})
    assert r.status_code == 201
    row = r.json()
    assert row["quantity"] == 30 and row["reserved"] == 0 and row["warehouse_id"] in (1, 2, 3, 4)
    again = client.post("/v1/inventory", json={"product_id": pid, "quantity": 99})      # rejoué : idempotent
    assert again.status_code == 200 and again.json()["quantity"] == 30
    assert client.post("/v1/inventory", json={"product_id": pid + 1, "warehouse_id": 999}).status_code == 404
    assert client.post("/v1/inventory", json={"product_id": pid + 1, "quantity": -1}).status_code == 422
    assert client.delete(f"/v1/inventory/{pid}").status_code == 204
    assert client.get(f"/v1/inventory/{pid}").status_code == 404
    assert client.delete(f"/v1/inventory/{pid}").status_code == 404


def test_cannot_delete_stock_line_with_reservations(order_id):
    pid = random.randint(6_000_000, 6_999_999)
    client.post("/v1/inventory", json={"product_id": pid, "quantity": 5})
    assert client.post("/v1/reservations", json={"order_id": order_id, "items": [{"product_id": pid, "quantity": 1}]}).status_code == 201
    assert client.delete(f"/v1/inventory/{pid}").status_code == 409        # une commande y touche : on garde
    client.post(f"/v1/reservations/{order_id}/release")


def test_stock_line_security():
    body = {"product_id": 7_000_001}
    assert TestClient(app).post("/v1/inventory", json=body).status_code == 401
    assert client.post("/v1/inventory", json=body, headers=auth("analyst")).status_code == 403
    assert client.post("/v1/inventory", json=body, headers=auth("logistics")).status_code == 403
    assert client.delete("/v1/inventory/7000001", headers=auth("catalog_manager")).status_code == 403
    ok = client.post("/v1/inventory", json=body, headers=auth("service_account"))
    assert ok.status_code in (200, 201)                                    # le Catalogue appelle avec ce rôle
    assert client.delete("/v1/inventory/7000001", headers=auth("service_account")).status_code == 204


def test_warehouses_fill_rate():
    ws = client.get("/v1/warehouses").json()
    assert len(ws) == 4
    for w in ws:
        assert 0 <= w["fill_rate"] and w["status"] in ("normal", "saturation_proche")


def test_reserve_confirm(order_id):
    ensure_stock(10, 5)
    before = client.get("/v1/inventory/10").json()
    r = client.post("/v1/reservations", json={"order_id": order_id, "items": [{"product_id": 10, "quantity": 2}]})
    assert r.status_code == 201 and r.json()["status"] == "RESERVED"
    assert available(10) == before["available"] - 2

    # Idempotence : la même demande rejouée ne réserve pas une 2e fois
    again = client.post("/v1/reservations", json={"order_id": order_id, "items": [{"product_id": 10, "quantity": 2}]})
    assert again.status_code == 200 and available(10) == before["available"] - 2

    c = client.post(f"/v1/reservations/{order_id}/confirm")
    assert c.json()["status"] == "CONFIRMED"
    after = client.get("/v1/inventory/10").json()
    assert after["quantity"] == before["quantity"] - 2 and after["reserved"] == before["reserved"]


def test_reserve_release_saga(order_id):
    ensure_stock(11, 3)
    before = available(11)
    client.post("/v1/reservations", json={"order_id": order_id, "items": [{"product_id": 11, "quantity": 3}]})
    assert available(11) == before - 3
    r = client.post(f"/v1/reservations/{order_id}/release")       # paiement refusé -> stock rendu
    assert r.json()["status"] == "RELEASED" and available(11) == before
    # On ne peut plus confirmer une réservation rendue
    assert client.post(f"/v1/reservations/{order_id}/confirm").status_code == 409


def test_all_or_nothing(order_id):
    ensure_stock(12, 1)
    before12 = available(12)
    too_much = available(13) + 1000
    r = client.post("/v1/reservations", json={"order_id": order_id, "items": [
        {"product_id": 12, "quantity": 1}, {"product_id": 13, "quantity": too_much}]})
    assert r.status_code == 409
    assert available(12) == before12                               # rien n'a été réservé


def test_validation():
    assert client.post("/v1/reservations", json={"order_id": 1, "items": []}).status_code == 422
    assert client.put("/v1/inventory/1", json={"quantity": -5}).status_code == 422


def test_security_401_403():
    anon = TestClient(app)
    assert anon.get("/v1/warehouses").status_code == 401                                   # pas de jeton
    assert anon.get("/v1/warehouses", headers={"Authorization": "Bearer faux"}).status_code == 401
    assert anon.get("/v1/warehouses", headers=auth("logistics")).status_code == 200
    assert anon.get("/v1/warehouses", headers=auth("catalog_manager")).status_code == 403   # rôle non autorisé
    body = {"order_id": 1, "items": [{"product_id": 1, "quantity": 1}]}
    assert anon.post("/v1/reservations", json=body, headers=auth("analyst")).status_code == 403


class _FakeProducer:
    def __init__(self):
        self.sent = []

    def produce(self, topic, key, value, on_delivery):
        import json
        self.sent.append((topic, key, json.loads(value)))

    def poll(self, timeout):
        return 0


def test_stock_events_published(order_id):
    """Chaque mouvement de stock publie un événement stock_changed (topic stock, clé = entrepôt)."""
    from app.routers import inventory as routes
    fake = _FakeProducer()
    routes.events.producer = fake
    try:
        ensure_stock(20, 2)
        client.post("/v1/reservations", json={"order_id": order_id, "items": [{"product_id": 20, "quantity": 1}]})
        client.post(f"/v1/reservations/{order_id}/release")
    finally:
        routes.events.producer = None
    changes = [e["change"] for t, k, e in fake.sent if t == "stock"]
    assert "RESERVED" in changes and "RELEASED" in changes
    key, resa = [(k, e) for t, k, e in fake.sent if e["change"] == "RESERVED"][0]
    assert resa["product_id"] == 20 and resa["order_id"] == order_id and key == str(resa["warehouse_id"])
