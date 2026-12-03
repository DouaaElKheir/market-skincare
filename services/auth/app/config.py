"""Configuration lue dans l'environnement (jamais de secret dans le code)."""
import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://auth_svc:changeme@localhost:5432/market")
ACCESS_TTL_S = 15 * 60            # jeton d'accès : 15 minutes (exigé par le sujet)
REFRESH_TTL_S = 7 * 24 * 3600     # jeton de renouvellement : 7 jours
# Mot de passe des comptes de démonstration créés au démarrage (lu dans le .env)
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
DEMO_USERS = [
    ("admin@market.test", "admin"),
    ("catalog@market.test", "catalog_manager"),
    ("analyst@market.test", "analyst"),
    ("logistics@market.test", "logistics"),
]
