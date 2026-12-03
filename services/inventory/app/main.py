"""Service Stock — point d'entrée FastAPI. Documentation interactive : /docs"""
import psycopg
from fastapi import FastAPI

from app import config, observability
from app.routers.inventory import router

app = FastAPI(title="Market — Service Stock", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health():
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "inventory"}
    except Exception:
        return {"status": "degraded", "service": "inventory"}


observability.setup(app, "inventory", health_check=health)
