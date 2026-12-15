"""
Tests de PATCH /v1/orders/{id}/status (suivi de livraison + événement Kafka « delivery_updated »).
Besoin : la base seedée seulement (Kafka est remplacé par un enregistreur). Exemple :
  DATABASE_URL=postgresql://orders_svc:changeme@localhost:5432/market pytest -q tests/test_delivery.py
Attention : le test fait avancer de vraies commandes du seed (une commande PAID devient DELIVERED).
"""
import time as _time

import jwt as _jwt
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import JWT_SECRET
from app.services import delivery


def auth(*roles, sub="test"):
    now = int(_time.time())
    t = _jwt.encode({"sub": sub, "roles": list(roles), "type": "access", "iat": now, "exp": now + 600},
                    JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {t}"}


client = TestClient(app, headers=auth("admin"))


@pytest.fixture
def published(monkeypatch):
    """Remplace l'envoi Kafka par une liste : on vérifie ce qui AURAIT été publié."""
    sent = []
    monkeypatch.setattr(delivery.events, "publish",
                        lambda topic, key, event_type, payload, **kw: sent.append((topic, key, event_type, payload)))
    return sent


def a_paid_order():
    rows = client.get("/v1/orders?status=PAID&limit=1").json()
    if not rows:
        pytest.skip("aucune commande PAID dans la base")
    return rows[0]["id"]


def patch(order_id, status, headers=None):
    return client.patch(f"/v1/orders/{order_id}/status", json={"status": status}, headers=headers)


def test_full_delivery_flow_publishes_one_event_per_step(published):
    oid = a_paid_order()
    h = auth("logistics", sub="logis@market.test")

    r = patch(oid, "PREPARING", h)
    assert r.status_code == 200 and r.json()["status"] == "PREPARING"
    r = patch(oid, "DELIVERED", h)
    assert r.status_code == 200 and r.json()["status"] == "DELIVERED"

    assert [(t, k, e) for t, k, e, _ in published] == [("deliveries", oid, "delivery_updated")] * 2
    first, second = published[0][3], published[1][3]
    assert (first["old_status"], first["new_status"]) == ("PAID", "PREPARING")
    assert (second["old_status"], second["new_status"]) == ("PREPARING", "DELIVERED")
    assert first["order_id"] == oid and first["updated_by"] == "logis@market.test"


def test_steps_cannot_be_skipped_or_repeated(published):
    oid = a_paid_order()
    assert patch(oid, "DELIVERED").status_code == 409          # PAID -> DELIVERED : il manque la préparation
    assert patch(oid, "PREPARING").status_code == 200
    assert patch(oid, "PREPARING").status_code == 409          # déjà en préparation
    assert len(published) == 1                                  # les refus ne publient rien


def test_unknown_order_and_invalid_status(published):
    assert patch(999999999, "PREPARING").status_code == 404
    assert client.patch("/v1/orders/1/status", json={"status": "PAID"}).status_code == 422
    assert client.patch("/v1/orders/1/status", json={"status": "CANCELLED"}).status_code == 422
    assert published == []


def test_security(published):
    oid = a_paid_order()
    assert TestClient(app).patch(f"/v1/orders/{oid}/status", json={"status": "PREPARING"}).status_code == 401
    for role in ("analyst", "catalog_manager", "service_account"):
        assert patch(oid, "PREPARING", auth(role)).status_code == 403
    assert published == []
    assert patch(oid, "PREPARING", auth("logistics")).status_code == 200
