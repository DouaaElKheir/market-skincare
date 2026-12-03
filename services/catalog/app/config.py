"""Configuration lue dans les variables d'environnement (jamais de secret dans le code)."""
import os

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "market")
