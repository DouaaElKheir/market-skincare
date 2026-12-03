"""Ingestion STREAMING vers la zone raw : tous les événements Kafka (commandes, stock, clics) arrivent dans le lac.

Usage : service lake-stream (démarre avec docker compose up).

Exactly-once : le checkpoint retient les offsets Kafka déjà écrits, et le puits Delta enregistre
l'identifiant de chaque micro-lot dans son journal : un lot rejoué après une panne n'est jamais écrit deux fois.
"""
import time

from . import config
from .extract import kafka_to_raw
from .spark import get_spark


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
    while query.isActive:
        time.sleep(30)
        p = query.lastProgress
        if p:
            print(f"   lot {p['batchId']} : {p['numInputRows']} événements écrits dans le lac")
    query.awaitTermination()


if __name__ == "__main__":
    main()
