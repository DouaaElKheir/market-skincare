"""
Tests du service Paiement sur un VRAI PostgreSQL (schéma + seed).
  DATABASE_URL=postgresql://payments_svc:changeme@localhost:5432/market pytest -q
"""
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

client = TestClient(app, headers=auth("service_account"))


@pytest.fixture
def order_id():
    return random.randint(10_000_000, 99_999_999)


def test_health():
    assert client.get("/health").json()["status"] == "ok"


def test_accepted_under_limit(order_id):
    r = client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 9990})
    assert r.status_code == 201
    assert r.json()["status"] == "ACCEPTED" and r.json()["reason"] is None


def test_refused_over_200_euros(order_id):
    r = client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 20001})
    assert r.status_code == 201
    assert r.json()["status"] == "REFUSED" and r.json()["reason"] == "AMOUNT_OVER_LIMIT"


def test_exactly_200_is_accepted(order_id):
    assert client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 20000}).json()["status"] == "ACCEPTED"


def test_idempotent_replay(order_id):
    first = client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 5000})
    again = client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 5000})
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    other = client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 7000})
    assert other.status_code == 409


def test_get_and_404(order_id):
    client.post("/v1/payments", json={"order_id": order_id, "amount_cents": 1500})
    assert client.get(f"/v1/payments/{order_id}").json()["amount_cents"] == 1500
    assert client.get("/v1/payments/1").status_code in (200, 404)
    assert client.get("/v1/payments/999999999").status_code == 404


def test_summary():
    s = client.get("/v1/payments/summary", headers=auth("analyst")).json()
    assert s["accepted"] > 0 and s["refused"] > 0 and 0 <= s["failure_rate_pct"] <= 100


def test_validation():
    assert client.post("/v1/payments", json={"order_id": 1, "amount_cents": 0}).status_code == 422
    assert client.post("/v1/payments", json={"amount_cents": 100}).status_code == 422


def test_security_401_403():
    anon = TestClient(app)
    body = {"order_id": 123, "amount_cents": 100}
    assert anon.post("/v1/payments", json=body).status_code == 401
    assert anon.post("/v1/payments", json=body, headers=auth("analyst")).status_code == 403   # un analyste n'encaisse pas
    assert anon.get("/v1/payments/summary", headers=auth("service_account")).status_code == 403
