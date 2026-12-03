"""Configuration lue dans l'environnement (jamais de secret dans le code)."""
import os

# Le service se connecte avec SON compte (inventory_svc) : il ne peut lire que le schéma inventory
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://inventory_svc:changeme@localhost:5432/market")
LOW_STOCK_ALERT = 90  # % de remplissage au-delà duquel un entrepôt est en « saturation proche »
