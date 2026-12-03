"""Connexion PostgreSQL. Une connexion courte par étape : on ne garde JAMAIS une transaction
ouverte pendant qu'on attend la réponse d'un autre service."""
import psycopg
from psycopg.rows import dict_row

from app import config


def connect():
    return psycopg.connect(config.DATABASE_URL, row_factory=dict_row)


def get_conn():
    with connect() as conn:
        yield conn
