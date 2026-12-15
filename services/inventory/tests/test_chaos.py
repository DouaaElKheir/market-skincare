"""Mode chaos : ces tests n'ont pas besoin de la base (la panne simulée répond avant d'y toucher)."""
import time

import jwt
from fastapi.testclient import TestClient

from app import chaos
from app.main import app
from app.security import JWT_SECRET

client = TestClient(app)


def auth(*roles):
    now = int(time.time())
    t = jwt.encode({"sub": "test", "roles": list(roles), "type": "access", "iat": now, "exp": now + 600},
                   JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {t}"}


def teardown_function():
    chaos.stop("test")


def test_seul_admin_declenche_le_chaos():
    assert client.post("/v1/inventory/chaos", json={"mode": "errors"}, headers=auth("logistics")).status_code == 403
    assert client.post("/v1/inventory/chaos", json={"mode": "errors"}).status_code == 401
    assert client.get("/v1/inventory/chaos", headers=auth("analyst")).json()["active"] is False


def test_mode_errors_renvoie_503_puis_s_arrete():
    r = client.post("/v1/inventory/chaos", json={"mode": "errors", "duration_s": 30}, headers=auth("admin"))
    assert r.json()["active"] is True and r.json()["mode"] == "errors"
    assert client.get("/v1/warehouses", headers=auth("admin")).status_code == 503     # sans toucher la base
    assert client.get("/health").json()["status"] == "degraded"
    client.post("/v1/inventory/chaos", json={"mode": "off"}, headers=auth("admin"))
    assert client.get("/v1/inventory/chaos", headers=auth("admin")).json()["active"] is False


def test_mode_latency_ralentit(monkeypatch):
    monkeypatch.setattr(chaos, "LATENCY_S", 0.3)
    client.post("/v1/inventory/chaos", json={"mode": "latency", "duration_s": 30}, headers=auth("admin"))
    start = time.perf_counter()
    client.get("/v1/route-inexistante")
    assert time.perf_counter() - start >= 0.3


def test_le_chaos_expire_tout_seul():
    chaos.start("errors", 10, "test")
    chaos._state["until"] = time.time() - 1          # on avance le temps
    assert chaos.current() is None


def test_duree_bornee():
    r = client.post("/v1/inventory/chaos", json={"mode": "errors", "duration_s": 3600}, headers=auth("admin"))
    assert r.status_code == 422
