"""Service Commandes — point d'entrée FastAPI. Documentation interactive : /docs"""
from fastapi import FastAPI
from prometheus_client import Gauge

from app import db, observability
from app.clients import services
from app.routers.orders import router

app = FastAPI(title="Market — Service Commandes", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health():
    try:
        with db.connect() as conn:
            conn.execute("SELECT 1")
        database = "ok"
    except Exception:
        database = "down"
    breakers = {c.name: c.state for c in (services.catalog, services.inventory, services.payments)}
    ok = database == "ok" and all(s == "closed" for s in breakers.values())
    return {"status": "ok" if ok else "degraded", "service": "orders",
            "database": database, "circuit_breakers": breakers}


observability.setup(app, "orders", health_check=health)

# État de chaque disjoncteur, lu par Prometheus : 0 = fermé (normal), 1 = half-open (test), 2 = ouvert (panne)
BREAKER_STATE = Gauge("circuit_breaker_state", "0 fermé, 1 half-open, 2 ouvert", ["target"])
_STATE_VALUE = {"closed": 0, "half-open": 1, "open": 2}
for _client in (services.catalog, services.inventory, services.payments):
    BREAKER_STATE.labels(_client.name).set_function(lambda c=_client: _STATE_VALUE.get(c.state, 2))
