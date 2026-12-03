"""Connexion PostgreSQL : une connexion par requête, fermée automatiquement."""
import psycopg
from psycopg.rows import dict_row

from app import config


def get_conn():
    # Dépendance FastAPI : ouvre une connexion, la donne à la route, puis la referme.
    # « with » = la transaction est validée (COMMIT) si tout va bien, annulée (ROLLBACK) en cas d'erreur.
    with psycopg.connect(config.DATABASE_URL, row_factory=dict_row) as conn:
        yield conn
