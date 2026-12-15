"""Configuration du Copilote : tout vient des variables d'environnement (jamais de clé dans le code)."""
import os

# --- Le modèle de langage (API compatible OpenAI : Gemini, Mistral, Groq... il suffit de changer ces 3 variables)
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-flash-latest")
LLM_FALLBACK_MODELS = [m.strip() for m in os.getenv("LLM_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.5-flash,gemini-flash-lite-latest").split(",") if m.strip()]
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("GEMINI_API_KEY", "")
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "15"))
LLM_CB_FAIL_MAX = int(os.getenv("LLM_CB_FAIL_MAX", "3"))          # circuit breaker : 3 échecs d'affilée -> coupé
LLM_CB_RESET_S = int(os.getenv("LLM_CB_RESET_S", "60"))           # ... pendant 60 s (on ne harcèle pas un quota épuisé)

# --- Les services interrogés (adresses internes Docker)
ORDERS_URL = os.getenv("ORDERS_URL", "http://orders-service:8000")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory-service:8000")
ANALYTICS_URL = os.getenv("ANALYTICS_URL", "http://analytics-service:8000")
CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog-service:8000")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
TOOL_TIMEOUT_S = float(os.getenv("TOOL_TIMEOUT_S", "5"))

# --- Garde-fous
MAX_QUESTION_CHARS = 500
MAX_HISTORY_TURNS = 6
MAX_TOOL_ROUNDS = 4                                               # l'agent ne boucle jamais plus de 4 fois
RATE_LIMIT_PER_MIN = int(os.getenv("COPILOT_RATE_LIMIT_PER_MIN", "10"))   # questions par minute et par utilisateur
