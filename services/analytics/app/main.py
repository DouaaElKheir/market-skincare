"""Service Analytics — l'API de l'onglet « Vue d'ensemble ». Documentation interactive : /docs"""
import psycopg
from fastapi import FastAPI
from prometheus_client import Gauge

from app import config, observability
from app.routers.dashboard import router

app = FastAPI(title="Market — Service Analytics", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health():
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "analytics"}
    except Exception:
        return {"status": "degraded", "service": "analytics"}


observability.setup(app, "analytics", health_check=health)


def _freshness():
    """Âge (en secondes) de la dernière mise à jour écrite par Spark. Cible du sujet pour l'analyste : < 60 s."""
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            v = conn.execute("SELECT EXTRACT(EPOCH FROM now() - MAX(updated_at)) FROM analytics.kpi_window").fetchone()[0]
            return float(v) if v is not None else -1
    except Exception:
        return -1


FRESHNESS = Gauge("dashboard_data_freshness_seconds", "Âge des chiffres temps réel (s) ; -1 si inconnu")
FRESHNESS.set_function(_freshness)
