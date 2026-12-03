"""Pseudonymisation (RGPD) : remplacer un identifiant personnel (email) par un code.

Le code = SHA-256( clé secrète | email normalisé ).
- Le même email donne toujours le même code : on peut encore compter les clients, relier leurs commandes.
- Sans la clé secrète, on ne peut pas retrouver l'email (même en essayant tous les emails d'un annuaire).
- Ce n'est PAS de l'anonymisation : avec la clé, on peut refaire le calcul. La donnée reste personnelle au sens du RGPD,
  mais elle est protégée.
"""
from pyspark.sql import Column
from pyspark.sql import functions as F

from . import config


def normalize_email(col: Column) -> Column:
    return F.lower(F.trim(col))                          # « Alice@Mail.com  » et « alice@mail.com » = la même personne


def pseudonymize(col: Column, key: str | None = None) -> Column:
    key = config.LAKE_PSEUDO_KEY if key is None else key
    if not key:
        raise RuntimeError("LAKE_PSEUDO_KEY manquante dans .env : pseudonymisation impossible")
    return F.sha2(F.concat(F.lit(key), F.lit("|"), normalize_email(col)), 256)
