"""Service Commandes — point d'entrée FastAPI. Documentation interactive : /docs"""
import logging

from fastapi import FastAPI

from app import db
from app.clients import services
from app.routers.orders import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")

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
