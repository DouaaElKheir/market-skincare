"""
Mode chaos : simule une panne du service Stock pour MONTRER la résilience (bonus, onglet Observabilité).
  - latency : chaque requête attend LATENCY_S secondes (le service Commandes coupe à 2 s -> retry -> disjoncteur)
  - errors  : chaque requête répond 503 (panne franche)
Sécurité : réservé au rôle admin, s'arrête TOUT SEUL au bout de duration_s (300 s maximum),
et /health, /metrics et la route du chaos elle-même ne sont jamais touchés.
"""
import asyncio
import logging
import threading
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from prometheus_client import Gauge

log = logging.getLogger("inventory.chaos")
MODES = ("latency", "errors")
LATENCY_S = 3.0
CHAOS_PATH = "/v1/inventory/chaos"

_lock = threading.Lock()
_state = {"mode": None, "until": 0.0, "by": None, "started_at": None}


def current():
    """L'état actuel, ou None si aucun chaos n'est actif (un chaos expiré s'arrête ici)."""
    with _lock:
        if _state["mode"] and time.time() >= _state["until"]:
            log.warning("chaos %s terminé (durée écoulée)", _state["mode"])
            _state.update(mode=None, until=0.0, by=None, started_at=None)
        if not _state["mode"]:
            return None
        return {"mode": _state["mode"], "by": _state["by"], "started_at": _state["started_at"],
                "remaining_s": round(_state["until"] - time.time())}


def start(mode: str, duration_s: int, by: str):
    with _lock:
        now = time.time()
        _state.update(mode=mode, until=now + duration_s, by=by, started_at=now)
    log.warning("CHAOS %s démarré par %s pour %s s", mode, by, duration_s)


def stop(by: str):
    with _lock:
        was = _state["mode"]
        _state.update(mode=None, until=0.0, by=None, started_at=None)
    if was:
        log.warning("chaos %s arrêté par %s", was, by)


ACTIVE = Gauge("chaos_active", "1 = panne simulée en cours sur ce service (mode chaos)", ["service", "mode"])
for _m in MODES:
    ACTIVE.labels("inventory", _m).set_function(lambda m=_m: 1 if (current() or {}).get("mode") == m else 0)


async def middleware(request: Request, call_next):
    path = request.url.path
    state = current() if path.startswith("/v1/") and not path.startswith(CHAOS_PATH) else None
    if state:
        if state["mode"] == "latency":
            await asyncio.sleep(LATENCY_S)
        elif state["mode"] == "errors":
            return JSONResponse({"detail": "Panne simulée (mode chaos)"}, status_code=503)
    return await call_next(request)
