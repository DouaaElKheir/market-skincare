"""Service Stock — point d'entrée FastAPI. Documentation interactive : /docs"""
import psycopg
from fastapi import FastAPI

from app import chaos, config, observability
from app.routers.chaos import router as chaos_router
from app.routers.inventory import router

app = FastAPI(title="Market — Service Stock", version="1.0.0")
app.include_router(chaos_router)          # AVANT les routes /inventory/{product_id} (sinon « chaos » serait lu comme un id)
app.include_router(router)
app.middleware("http")(chaos.middleware)  # ajouté AVANT observability.setup : la mesure englobe la panne simulée


@app.get("/health")
def health():
    if chaos.current():                   # panne simulée : le service se déclare dégradé (alerte ServiceDegrade)
        return {"status": "degraded", "service": "inventory", "chaos": chaos.current()["mode"]}
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "inventory"}
    except Exception:
        return {"status": "degraded", "service": "inventory"}


observability.setup(app, "inventory", health_check=health)
