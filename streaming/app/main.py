"""
Job Spark Structured Streaming de Market (volet 4).

  Kafka orders  ─► chiffres par fenêtre de 30 s ─► analytics.kpi_window  (+ alertes pic / paiements refusés)
  Kafka clicks  ─► navigation par fenêtre        ─► analytics.clicks_window
  Kafka clicks  ─► visites (session window)      ─► analytics.abandoned_carts (+ alerte panier > 100 €)
  Kafka stock   ─► stock disponible <= seuil     ─► analytics.alerts (rupture imminente)

Chaque requête a son CHECKPOINT : si le job s'arrête, il repart exactement là où il en était
(offsets Kafka déjà lus + état des fenêtres en cours), sans perte ni double comptage.
"""
import logging

from pyspark.sql import SparkSession

from app import config, metrics, sinks, transforms
from app.schemas import CLICK, ORDER, STOCK

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [streaming] %(name)s : %(message)s")
log = logging.getLogger("streaming")


def read(spark, topic):
    """Source du flux : Kafka en production ; des fichiers JSON dans les tests (même colonne « value »)."""
    if config.SOURCE == "files":
        return spark.readStream.text(f"{config.FILES_DIR}/{topic}")
    return (spark.readStream.format("kafka")
            .option("kafka.bootstrap.servers", config.KAFKA_BOOTSTRAP_SERVERS)
            .option("subscribe", topic)
            .option("startingOffsets", "earliest")      # au tout premier démarrage : tout l'historique du topic
            .option("failOnDataLoss", "false")
            .load())


def start_queries(spark):
    orders = transforms.parse(read(spark, "orders"), ORDER)
    stock = transforms.parse(read(spark, "stock"), STOCK)
    clicks = transforms.parse(read(spark, "clicks"), CLICK)

    def query(df, name, sink, mode):
        return (df.writeStream.queryName(name).outputMode(mode)
                .foreachBatch(sink)
                .option("checkpointLocation", f"{config.CHECKPOINT_DIR}/{name}")
                .trigger(processingTime=config.TRIGGER)
                .start())

    return [
        query(transforms.order_kpis(orders), "kpis_commandes", sinks.write_kpis, "update"),
        query(transforms.click_counts(clicks), "clics", sinks.write_clicks, "update"),
        query(transforms.sessions(clicks), "paniers_abandonnes", sinks.write_abandoned, "append"),
        query(stock, "alertes_stock", sinks.write_stock_alerts, "append"),
    ]


def build_spark():
    builder = (SparkSession.builder.appName("market-streaming")
               .config("spark.sql.session.timeZone", "UTC")
               .config("spark.sql.shuffle.partitions", "3")     # petit volume : 3 partitions, comme Kafka
               .config("spark.ui.port", "4040"))                # interface Spark : http://localhost:4040
    if config.SOURCE == "kafka":
        builder = (builder.config("spark.jars.packages", config.SPARK_KAFKA_PACKAGE)
                          .config("spark.jars.ivy", config.IVY_DIR))
    return builder.getOrCreate()


def main():
    spark = build_spark()
    spark.sparkContext.setLogLevel("WARN")
    metrics.start(spark, config.METRICS_PORT)
    queries = start_queries(spark)
    log.info("%d requêtes streaming démarrées : %s", len(queries), [q.name for q in queries])
    spark.streams.awaitAnyTermination()


if __name__ == "__main__":
    main()
