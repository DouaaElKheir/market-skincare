"""Connexion PostgreSQL. Une connexion courte par étape : on ne garde JAMAIS une transaction
ouverte pendant qu'on attend la réponse d'un autre service.

Optimisation (mesurée par scripts/test_charge.ps1) : un POOL de connexions. Sans pool, chaque requête ouvrait
une nouvelle connexion : PostgreSQL crée alors un processus et refait l'authentification (SCRAM) à chaque fois.
Avec le pool, les connexions sont ouvertes une fois puis réutilisées. Même usage qu'avant :
`with db.connect() as conn:` -> validée (COMMIT) à la sortie, annulée (ROLLBACK) en cas d'erreur."""
import atexit
import threading

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app import config

_pool = None
_lock = threading.Lock()


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _lock:
            if _pool is None:
                _pool = ConnectionPool(config.DATABASE_URL, min_size=config.DB_POOL_MIN, max_size=config.DB_POOL_MAX,
                                       timeout=config.DB_POOL_TIMEOUT_S, kwargs={"row_factory": dict_row},
                                       name="orders", open=True)
                atexit.register(_pool.close)      # arrêt propre : les connexions sont rendues à PostgreSQL
    return _pool


def connect():
    return pool().connection()


def get_conn():
    with connect() as conn:
        yield conn
