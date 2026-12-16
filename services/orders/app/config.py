"""Configuration lue dans l'environnement (jamais de secret dans le code)."""
import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://orders_svc:changeme@localhost:5432/market")
DB_POOL_MIN = int(os.getenv("DB_POOL_MIN", "2"))                # pool : connexions ouvertes en permanence
DB_POOL_MAX = int(os.getenv("DB_POOL_MAX", "10"))               # ... et au plus 10 par instance (2 instances = 20 < 100 de PostgreSQL)
DB_POOL_TIMEOUT_S = float(os.getenv("DB_POOL_TIMEOUT_S", "5"))  # attente max d'une connexion libre

# Adresses des autres services (dans Docker : le nom du service, ex. http://inventory-service:8000)
CATALOG_URL = os.getenv("CATALOG_URL", "http://localhost:8001")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8002")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://localhost:8003")

# Résilience
HTTP_TIMEOUT_S = float(os.getenv("HTTP_TIMEOUT_S", "2"))        # timeout : on n'attend jamais plus de 2 s
RETRY_ATTEMPTS = int(os.getenv("RETRY_ATTEMPTS", "3"))           # retry : 3 tentatives au maximum
CB_FAIL_MAX = int(os.getenv("CB_FAIL_MAX", "3"))                 # circuit breaker : s'ouvre après 3 échecs
CB_RESET_TIMEOUT_S = int(os.getenv("CB_RESET_TIMEOUT_S", "15"))  # ... et retente au bout de 15 s
BULKHEAD_MAX_CONCURRENT = int(os.getenv("BULKHEAD_MAX_CONCURRENT", "10"))  # bulkhead : 10 appels simultanés max par service
