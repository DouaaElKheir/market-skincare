"""Métriques propres au Copilote (en plus des métriques communes de observability.py)."""
from prometheus_client import Counter, Gauge, Histogram

QUESTIONS = Counter("copilot_questions_total", "Questions posées au Copilote", ["mode"])    # mode : llm | secours
TOOL_CALLS = Counter("copilot_tool_calls_total", "Appels d'outils", ["name", "status"])     # ok | erreur | refuse
LLM_LATENCY = Histogram("copilot_llm_duration_seconds", "Durée d'un appel au modèle de langage",
                        buckets=(0.5, 1, 2, 5, 10, 20, 30))
LLM_ERRORS = Counter("copilot_llm_errors_total", "Appels au modèle en échec", ["reason"])   # quota | timeout | http | circuit
LLM_CIRCUIT_OPEN = Gauge("copilot_llm_circuit_open", "1 = on n'appelle plus le modèle (mode de secours)")
