"""
Client HTTP résilient : timeout + retry + circuit breaker + bulkhead.
Chaque service appelé (Catalogue, Stock, Paiement) a SON propre client, donc son propre disjoncteur
et sa propre limite d'appels simultanés : une panne du Stock ne bloque pas les appels au Catalogue.
"""
import logging
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pybreaker
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from app import config
from app.security import service_token

log = logging.getLogger("orders.resilience")


class ServerError(Exception):
    """Le service a répondu 5xx : panne de son côté (on peut réessayer)."""


class ServiceUnavailable(Exception):
    """Le service est injoignable : circuit ouvert, timeout, bulkhead plein ou 5xx persistants.
    maybe_sent = True si la requête a pu arriver au service (timeout, 5xx) : elle a peut-être été traitée.
    maybe_sent = False si elle n'est jamais partie (circuit ouvert, bulkhead plein)."""

    def __init__(self, message, maybe_sent=False):
        super().__init__(message)
        self.maybe_sent = maybe_sent


class ResilientClient:
    def __init__(self, name: str, base_url: str):
        self.name = name
        self.base_url = base_url.rstrip("/")
        # Circuit breaker : après CB_FAIL_MAX échecs d'affilée, il « s'ouvre » et refuse les appels
        # immédiatement pendant CB_RESET_TIMEOUT_S secondes, puis laisse passer un appel test.
        self.breaker = pybreaker.CircuitBreaker(
            fail_max=config.CB_FAIL_MAX, reset_timeout=config.CB_RESET_TIMEOUT_S, name=name)
        # Bulkhead : nombre maximum d'appels simultanés vers CE service
        self.bulkhead = threading.BoundedSemaphore(config.BULKHEAD_MAX_CONCURRENT)

    @property
    def is_open(self) -> bool:
        """Vrai si le circuit est ouvert ET que le délai de repos n'est pas écoulé.
        Une fois le délai passé, on laisse passer un appel test (état « half-open »)."""
        if self.breaker.current_state != "open":
            return False
        opened_at = self.breaker._state_storage.opened_at
        return opened_at is not None and datetime.now(timezone.utc) < opened_at + timedelta(seconds=self.breaker.reset_timeout)

    @property
    def state(self) -> str:
        return self.breaker.current_state          # "closed" (normal), "open" (coupé), "half-open" (test)

    def _send_once(self, method, path, json):
        # Chaque appel porte un jeton court (60 s) du rôle service_account : les autres services
        # vérifient ce jeton comme n'importe quel autre ; Commandes n'a que les droits nécessaires.
        headers = {"Authorization": f"Bearer {service_token('orders')}"}
        r = httpx.request(method, self.base_url + path, json=json, headers=headers, timeout=config.HTTP_TIMEOUT_S)
        if r.status_code >= 500:
            raise ServerError(f"{self.name} a répondu {r.status_code}")
        return r                                     # 2xx et 4xx : réponses normales, pas des pannes

    def _send_with_retry(self, method, path, json):
        # Retry : on réessaie seulement les erreurs passagères (réseau, timeout, 5xx),
        # avec une attente qui double à chaque fois (0,2 s, 0,4 s...). Jamais les 4xx.
        retrying = Retrying(
            stop=stop_after_attempt(config.RETRY_ATTEMPTS),
            wait=wait_exponential(multiplier=0.2, max=1),
            retry=retry_if_exception_type((httpx.TransportError, ServerError)),
            reraise=True,
        )
        return retrying(self._send_once, method, path, json)

    def request(self, method: str, path: str, json=None) -> httpx.Response:
        if not self.bulkhead.acquire(timeout=0.5):
            log.warning("bulkhead plein pour %s", self.name)
            raise ServiceUnavailable(f"{self.name} : trop d'appels en cours (bulkhead)")
        try:
            return self.breaker.call(self._send_with_retry, method, path, json)
        except pybreaker.CircuitBreakerError:
            log.warning("circuit OUVERT pour %s : appel refusé sans attendre", self.name)
            raise ServiceUnavailable(f"{self.name} indisponible (circuit ouvert)")
        except (httpx.TransportError, ServerError) as e:
            log.warning("échec d'appel à %s après %s tentatives : %s", self.name, config.RETRY_ATTEMPTS, e)
            raise ServiceUnavailable(f"{self.name} indisponible ({type(e).__name__})", maybe_sent=True)
        finally:
            self.bulkhead.release()
