"""Service Auth — point d'entrée FastAPI. Documentation interactive : /docs"""
import logging
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI
from psycopg.rows import dict_row

from app import config, observability
from app.repositories import users_repository as repo
from app.routers.auth import router

log = logging.getLogger("auth")

def create_demo_users():
    """Crée les comptes de démonstration (un par rôle) s'ils n'existent pas encore.
    Le mot de passe vient de DEMO_PASSWORD dans le .env : aucun mot de passe n'est écrit dans le code."""
    if not config.DEMO_PASSWORD:
        log.warning("DEMO_PASSWORD vide : aucun compte de démonstration créé")
        return
    # Au tout premier démarrage, PostgreSQL peut encore exécuter ses scripts d'initialisation :
    # on réessaie toutes les 3 s pendant 1 min au lieu d'abandonner au premier échec.
    for attempt in range(1, 21):
        try:
            with psycopg.connect(config.DATABASE_URL, row_factory=dict_row) as conn:
                for email, role in config.DEMO_USERS:
                    if repo.create_user(conn, email, config.DEMO_PASSWORD, [role]):
                        log.info("compte de démonstration créé : %s (%s)", email, role)
            return
        except psycopg.OperationalError:
            log.warning("base pas encore prête (essai %d/20), nouvel essai dans 3 s", attempt)
            time.sleep(3)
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


observability.setup(app, "auth", health_check=health)
