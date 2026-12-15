"""
Client du modèle de langage. Il parle le format « OpenAI chat/completions », que Gemini, Mistral, Groq... acceptent
tous : changer de fournisseur = changer LLM_BASE_URL, LLM_MODEL et la clé, sans toucher au code.

Résilience (comme les appels entre nos services) : timeout, un retry sur 429/5xx, et un circuit breaker.
Si le quota gratuit est épuisé, le circuit s'ouvre et l'agent passe en MODE DE SECOURS (voir agent.py).
"""
import json
import logging
import threading
import time

import httpx

from app import config, observability_metrics as M

log = logging.getLogger("copilot.llm")


class LLMUnavailable(Exception):
    """Pas de clé, quota épuisé, timeout, circuit ouvert : l'agent bascule en mode de secours."""

    def __init__(self, message, reason="http"):
        super().__init__(message)
        self.reason = reason


def _why(r) -> str:
    """Le message d'erreur du fournisseur, sur une ligne (il ne contient jamais notre clé)."""
    try:
        d = r.json()
        d = d[0] if isinstance(d, list) and d else d
        msg = (d.get("error") or {}).get("message") or ""
    except Exception:
        msg = r.text
    return " ".join(str(msg).split())[:140]


class OpenAICompatLLM:
    def __init__(self, base_url=None, model=None, api_key=None):
        self.base_url = (base_url or config.LLM_BASE_URL).rstrip("/")
        self.model = model or config.LLM_MODEL
        self.models = [self.model] + [m for m in config.LLM_FALLBACK_MODELS if m != self.model]
        self.last_model = self.model
        self.api_key = config.LLM_API_KEY if api_key is None else api_key
        self._fails = 0
        self._opened_at = None
        self._lock = threading.Lock()

    # --- circuit breaker minimal : fermé -> (N échecs) -> ouvert pendant LLM_CB_RESET_S -> un appel test
    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "closed"
            return "open" if time.monotonic() - self._opened_at < config.LLM_CB_RESET_S else "half-open"

    def _record(self, ok: bool):
        with self._lock:
            if ok:
                self._fails, self._opened_at = 0, None
            else:
                self._fails += 1
                if self._fails >= config.LLM_CB_FAIL_MAX:
                    self._opened_at = time.monotonic()
        M.LLM_CIRCUIT_OPEN.set(1 if self.state == "open" else 0)

    def chat(self, messages, tools=None) -> dict:
        """Retourne {"content": str|None, "tool_calls": [{"id", "name", "arguments": dict}]}."""
        if not self.configured:
            raise LLMUnavailable("aucune clé de modèle configurée", "no_key")
        if self.state == "open":
            M.LLM_ERRORS.labels("circuit").inc()
            raise LLMUnavailable("circuit ouvert : le modèle n'est plus appelé pendant quelques instants", "circuit")

        body = {"messages": messages, "temperature": 0.2}
        if tools:
            body["tools"] = tools
        last = None
        # Plan B entre modèles : si le premier est surchargé (503) ou lent, on essaie le suivant avant d'abandonner.
        for model in self.models:
            body["model"] = model
            try:
                out = self._call(body)
                self.last_model = model
                return out
            except LLMUnavailable as e:
                last = e
                log.warning("modèle %s indisponible : %s -> suivant", model, e)
                if e.reason in ("no_key", "auth"):
                    break
        M.LLM_ERRORS.labels(last.reason).inc()
        self._record(False)
        raise last

    def _call(self, body) -> dict:
        last = None
        for attempt in (1, 2):                                     # un seul retry, et seulement sur 429
            start = time.perf_counter()
            try:
                r = httpx.post(self.base_url + "/chat/completions", json=body, timeout=config.LLM_TIMEOUT_S,
                               headers={"Authorization": f"Bearer {self.api_key}"})
                M.LLM_LATENCY.observe(time.perf_counter() - start)
            except httpx.TimeoutException:
                raise LLMUnavailable("le modèle n'a pas répondu à temps", "timeout")
            except httpx.HTTPError as e:
                raise LLMUnavailable(f"modèle injoignable ({type(e).__name__})", "http")
            if r.status_code == 429:
                last = LLMUnavailable("quota du modèle atteint", "quota")
                if attempt == 1:
                    time.sleep(1.0)
                continue
            if r.status_code >= 500:
                raise LLMUnavailable(f"le modèle a répondu {r.status_code} : {_why(r)}", "http")
            if r.status_code in (401, 403):
                log.error("clé refusée : %s", r.status_code)
                raise LLMUnavailable(f"clé refusée ({r.status_code})", "auth")
            if r.status_code >= 400:
                log.error("le modèle refuse la requête : %s %s", r.status_code, _why(r))
                raise LLMUnavailable(f"le modèle refuse la requête ({r.status_code}) : {_why(r)}", "http")
            return self._parse(r.json())
        raise last

    def _parse(self, data) -> dict:
        self._record(True)
        msg = data["choices"][0]["message"]
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            call = {"id": c.get("id") or f"call_{len(calls)}", "name": c["function"]["name"], "arguments": args}
            if c.get("extra_content"):                 # Gemini 3 : la « signature de réflexion » doit être renvoyée telle quelle
                call["extra_content"] = c["extra_content"]
            calls.append(call)
        return {"content": msg.get("content"), "tool_calls": calls}
