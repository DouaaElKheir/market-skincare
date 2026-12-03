"""Tests du client résilient, sans aucun autre service : on vise un port où personne n'écoute."""
import time

import pytest

from app import config
from app.clients.resilience import ResilientClient, ServiceUnavailable


def test_circuit_breaker_opens_after_failures(monkeypatch):
    monkeypatch.setattr(config, "RETRY_ATTEMPTS", 1)
    client = ResilientClient("dead", "http://127.0.0.1:1")     # port 1 : personne n'écoute
    for _ in range(config.CB_FAIL_MAX):
        with pytest.raises(ServiceUnavailable):
            client.request("GET", "/health")
    assert client.state == "open"

    # Circuit ouvert : l'appel est refusé immédiatement, sans même essayer le réseau
    start = time.perf_counter()
    with pytest.raises(ServiceUnavailable, match="circuit ouvert"):
        client.request("GET", "/health")
    assert time.perf_counter() - start < 0.05


def test_retry_makes_several_attempts(monkeypatch):
    monkeypatch.setattr(config, "RETRY_ATTEMPTS", 3)
    client = ResilientClient("dead2", "http://127.0.0.1:1")
    calls = {"n": 0}
    real = client._send_once

    def counting(*a):
        calls["n"] += 1
        return real(*a)

    monkeypatch.setattr(client, "_send_once", counting)
    with pytest.raises(ServiceUnavailable):
        client.request("GET", "/health")
    assert calls["n"] == 3


def test_circuit_closes_again_after_reset(monkeypatch):
    """Après le délai de repos, le circuit laisse passer un appel test ; s'il réussit, il se referme."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    monkeypatch.setattr(config, "RETRY_ATTEMPTS", 1)
    monkeypatch.setattr(config, "CB_RESET_TIMEOUT_S", 1)

    class Ok(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
        def log_message(self, *a): pass

    server = HTTPServer(("127.0.0.1", 0), Ok)
    port = server.server_address[1]
    server.server_close()                                     # le port est libre : le « service » est en panne

    client = ResilientClient("flaky", f"http://127.0.0.1:{port}")
    for _ in range(config.CB_FAIL_MAX):
        with pytest.raises(ServiceUnavailable):
            client.request("GET", "/")
    assert client.is_open

    server = HTTPServer(("127.0.0.1", port), Ok)              # le service redémarre
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(1.1)                                            # délai de repos écoulé
    assert not client.is_open
    assert client.request("GET", "/").status_code == 200     # appel test réussi
    assert client.state == "closed"
    server.shutdown()
