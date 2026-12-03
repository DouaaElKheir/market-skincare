import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://analytics_svc:changeme@localhost:5432/market")
