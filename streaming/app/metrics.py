"""
Surveillance du flux (exigée par le sujet : messages par seconde, retard de lecture, erreurs).
Un « listener » reçoit le rapport de chaque micro-lot et met à jour des métriques Prometheus (port 9108).
"""
import logging

from prometheus_client import Counter, Gauge, start_http_server
from pyspark.sql.streaming import StreamingQueryListener

log = logging.getLogger("streaming.metrics")

INPUT_RATE = Gauge("spark_stream_input_rows_per_second", "Messages reçus par seconde", ["query"])
PROCESSED_RATE = Gauge("spark_stream_processed_rows_per_second", "Messages traités par seconde", ["query"])
BATCH_MS = Gauge("spark_stream_batch_duration_ms", "Durée du dernier micro-lot (ms)", ["query"])
LAG = Gauge("spark_stream_kafka_lag_messages", "Retard : messages présents dans Kafka mais pas encore lus", ["query"])
LATE = Gauge("spark_stream_rows_dropped_by_watermark", "Événements écartés car arrivés trop en retard (dernier lot)", ["query"])
BATCHES = Counter("spark_stream_batches_total", "Micro-lots traités", ["query"])
FAILURES = Counter("spark_stream_query_failures_total", "Requêtes streaming arrêtées sur erreur", ["query"])


class PrometheusListener(StreamingQueryListener):
    def onQueryStarted(self, event):
        log.info("requête démarrée : %s", event.name)

    def onQueryProgress(self, event):
        p = event.progress
        name = p.name or "sans_nom"
        INPUT_RATE.labels(name).set(p.inputRowsPerSecond or 0)
        PROCESSED_RATE.labels(name).set(p.processedRowsPerSecond or 0)
        BATCH_MS.labels(name).set((p.durationMs or {}).get("triggerExecution", 0))
        BATCHES.labels(name).inc()
        lag = 0.0
        for source in p.sources or []:
            m = source.metrics or {}                 # métriques fournies par la source Kafka
            lag += float(m.get("maxOffsetsBehindLatest", 0) or 0)
        LAG.labels(name).set(lag)
        LATE.labels(name).set(sum(op.numRowsDroppedByWatermark for op in (p.stateOperators or [])))

    def onQueryIdle(self, event):
        pass

    def onQueryTerminated(self, event):
        if event.exception:
            FAILURES.labels(str(event.id)).inc()
            log.error("requête arrêtée sur erreur : %s", event.exception)


def start(spark, port):
    start_http_server(port)
    spark.streams.addListener(PrometheusListener())
    log.info("métriques du flux exposées sur le port %d (/metrics)", port)
