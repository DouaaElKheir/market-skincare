"""Configuration lue dans l'environnement (jamais de secret dans le code)."""
import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://payments_svc:changeme@localhost:5432/market")
# Règle de l'exemple Market : refus au-dessus de 200 € (en centimes). Modifiable sans toucher au code.
MAX_AMOUNT_CENTS = int(os.getenv("PAYMENT_MAX_AMOUNT_CENTS", "20000"))
