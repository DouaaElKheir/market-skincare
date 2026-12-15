"""Configuration lue dans les variables d'environnement (jamais de secret dans le code)."""
import os

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "market")

# Appels vers les autres services (jamais d'accès direct à leurs données)
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8002")
ORDERS_URL = os.getenv("ORDERS_URL", "http://localhost:8004")
HTTP_TIMEOUT_S = float(os.getenv("HTTP_TIMEOUT_S", "3"))
