"""Service Paiement — point d'entrée FastAPI. Documentation interactive : /docs"""
import psycopg
from fastapi import FastAPI

from app import config, observability
from app.routers.payments import router

app = FastAPI(title="Market — Service Paiement", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health():
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "payments"}
    except Exception:
        return {"status": "degraded", "service": "payments"}


observability.setup(app, "payments", health_check=health)
