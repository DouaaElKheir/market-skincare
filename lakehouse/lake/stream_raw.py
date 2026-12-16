"""Ingestion STREAMING vers la zone raw : tous les événements Kafka (commandes, stock, clics) arrivent dans le lac.

Usage : service lake-stream (démarre avec docker compose up).

Exactly-once : le checkpoint retient les offsets Kafka déjà écrits, et le puits Delta enregistre
l'identifiant de chaque micro-lot dans son journal : un lot rejoué après une panne n'est jamais écrit deux fois.
"""
import threading
import time

from . import config
from .extract import kafka_to_raw
from .spark import get_spark


def compact_forever(spark, stop: threading.Event) -> None:
    """Toutes les heures : OPTIMIZE de raw/kafka/events (des milliers de petits fichiers -> quelques gros).
    Fait ICI, dans le programme qui écrit la table : sur S3, Delta n'accepte qu'un seul écrivain à la fois,
    et dans un même programme les écritures sont sérialisées. OPTIMIZE n'entre pas en conflit avec les ajouts du flux."""
    from .compaction import compact, stats
    if stop.wait(120):                                   # on laisse le flux démarrer
        return
    while not stop.is_set():
        try:
            avant = stats(spark)
            c = compact(spark)
            print(f"   compaction : {avant['fichiers']} -> {stats(spark)['fichiers']} fichiers "
                  f"({c['retires']} regroupés en {c['ajoutes']}, {c['duree_s']} s)", flush=True)
        except Exception as e:                           # la compaction ne doit JAMAIS arrêter l'ingestion
            print(f"   compaction ignorée : {type(e).__name__} : {str(e)[:200]}", flush=True)
        stop.wait(config.COMPACT_EVERY_S)


def main():
    spark = get_spark("lake-stream-raw", kafka=True)
    source = (spark.readStream.format("kafka")
              .option("kafka.bootstrap.servers", config.KAFKA_BOOTSTRAP_SERVERS)
              .option("subscribe", config.KAFKA_TOPICS)
              .option("startingOffsets", "earliest")        # 1er démarrage : tout l'historique encore gardé par Kafka
              .option("failOnDataLoss", "false")            # si Kafka a déjà supprimé de vieux messages : on continue
              .load())

    query = (kafka_to_raw(source).writeStream
             .format(config.LAKE_FORMAT)
             .outputMode("append")                          # raw : on ajoute, on ne modifie jamais
             .partitionBy("topic", "_ingest_date")          # un dossier par topic et par jour
             .option("checkpointLocation", config.path("_checkpoints", "raw_kafka_events"))
             .trigger(processingTime=config.STREAM_TRIGGER)
             .queryName("lac_raw_kafka")
             .start(config.path("raw", "kafka", "events")))

    print(f"Flux Kafka -> {config.path('raw', 'kafka', 'events')} démarré (toutes les {config.STREAM_TRIGGER})")
    stop = threading.Event()
    if config.LAKE_FORMAT == "delta" and config.COMPACT_EVERY_S > 0:
        threading.Thread(target=compact_forever, args=(spark, stop), daemon=True, name="compaction").start()
    while query.isActive:
        time.sleep(30)
        p = query.lastProgress
        if p:
            print(f"   lot {p['batchId']} : {p['numInputRows']} événements écrits dans le lac")
    stop.set()
    query.awaitTermination()


if __name__ == "__main__":
    main()
