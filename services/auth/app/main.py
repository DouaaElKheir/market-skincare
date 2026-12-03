"""Service Auth — point d'entrée FastAPI. Documentation interactive : /docs"""
import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI
from psycopg.rows import dict_row

from app import config
from app.repositories import users_repository as repo
from app.routers.auth import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
log = logging.getLogger("auth")

def create_demo_users():
    """Crée les comptes de démonstration (un par rôle) s'ils n'existent pas encore.
    Le mot de passe vient de DEMO_PASSWORD dans le .env : aucun mot de passe n'est écrit dans le code."""
    if not config.DEMO_PASSWORD:
        log.warning("DEMO_PASSWORD vide : aucun compte de démonstration créé")
        return
    try:
        with psycopg.connect(config.DATABASE_URL, row_factory=dict_row) as conn:
            for email, role in config.DEMO_USERS:
                if repo.create_user(conn, email, config.DEMO_PASSWORD, [role]):
                    log.info("compte de démonstration créé : %s (%s)", email, role)
    except psycopg.OperationalError:
        log.error("base indisponible au démarrage : comptes de démonstration non créés")


@asynccontextmanager
async def lifespan(app):
    create_demo_users()        # exécuté une fois, au démarrage du service
    yield


app = FastAPI(title="Market — Service Auth", version="1.0.0", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health():
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "auth"}
    except Exception:
        return {"status": "degraded", "service": "auth"}
