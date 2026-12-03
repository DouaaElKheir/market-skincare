"""
Observabilité commune à tous les services : métriques Prometheus, traces OpenTelemetry, logs lisibles.
Ce fichier est IDENTIQUE dans chaque service (app/observability.py).

  - Métriques : GET /metrics, lu toutes les 5 s par Prometheus. MÊMES NOMS dans tous les services.
  - Traces    : chaque requête devient une « trace » envoyée à Jaeger ; le trace_id voyage d'un service
                à l'autre (en-tête traceparent), donc une commande se suit de bout en bout.
  - Logs      : une ligne par événement, avec l'heure, le service et le trace_id.
"""
import logging
import os
import time

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

# ------------------------------------------------------------------ Métriques (mêmes noms partout)
REQUESTS = Counter("http_requests_total", "Nombre de requêtes HTTP reçues",
                   ["service", "method", "route", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Temps de réponse des requêtes HTTP",
                    ["service", "method", "route"],
                    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))
HEALTHY = Gauge("service_healthy", "1 = le service et ses dépendances vont bien, 0 = dégradé", ["service"])


class _TraceIdFilter(logging.Filter):
    """Ajoute le trace_id et le nom du service à chaque ligne de log."""

    def __init__(self, service):
        super().__init__()
        self.service = service

    def filter(self, record):
        record.service = self.service
        record.trace_id = "-"
        try:
            from opentelemetry import trace
            ctx = trace.get_current_span().get_span_context()
            if ctx.is_valid:
                record.trace_id = format(ctx.trace_id, "032x")
        except Exception:
            pass
        return True


def _setup_logging(service):
    handler = logging.StreamHandler()
    handler.addFilter(_TraceIdFilter(service))
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-7s [%(service)s] trace=%(trace_id)s %(name)s : %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)       # évite une ligne par appel HTTP sortant


def _setup_tracing(app, service):
    """Traces OpenTelemetry, envoyées à Jaeger seulement si OTEL_EXPORTER_OTLP_ENDPOINT est défini."""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")   # une trace par requête reçue
    HTTPXClientInstrumentor().instrument()                                    # + les appels sortants (Commandes -> autres)


def setup(app: FastAPI, service: str, health_check=None):
    """À appeler une fois dans main.py : setup(app, "orders", health_check=health)."""
    _setup_logging(service)
    _setup_tracing(app, service)

    @app.middleware("http")
    async def measure(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        # On enregistre le MODÈLE de la route (/v1/orders/{order_id}) et pas l'adresse réelle
        # (/v1/orders/5012) : sinon on créerait une série de métriques par commande.
        route = request.scope.get("route")
        path = route.path if route is not None else "autre"
        if path not in ("/metrics", "/health"):
            LATENCY.labels(service, request.method, path).observe(time.perf_counter() - start)
            REQUESTS.labels(service, request.method, path, str(response.status_code)).inc()
        return response

    if health_check is not None:
        # Évaluée à chaque lecture de /metrics par Prometheus
        HEALTHY.labels(service).set_function(lambda: 1 if health_check().get("status") == "ok" else 0)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
