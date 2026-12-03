"""Extraction des sources vers la zone raw.

Principe de la zone raw : on garde la donnée TELLE QU'ELLE ARRIVE, sans la corriger ni la typer.
Pour les bases (PostgreSQL, MongoDB) et Kafka, chaque ligne est stockée en texte JSON (colonne payload) :
si la source ajoute une colonne demain, le lac l'accepte sans rien casser. Le typage se fait en staging.
"""
import json
from datetime import datetime

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

RAW_SCHEMA = StructType([
    StructField("source", StringType(), False),     # système d'origine : postgres, mongo...
    StructField("entity", StringType(), False),     # table ou collection : orders.orders, catalog...
    StructField("payload", StringType(), False),    # la ligne d'origine, en JSON, sans modification
])


def fetch_postgres(dsn: str, table: str) -> list[str]:
    """Toutes les lignes d'une table PostgreSQL, chacune convertie en JSON par PostgreSQL lui-même."""
    import psycopg
    from psycopg import sql
    schema, name = table.split(".")
    query = sql.SQL("SELECT row_to_json(t)::text FROM {}.{} AS t").format(sql.Identifier(schema), sql.Identifier(name))
    with psycopg.connect(dsn) as conn:
        return [r[0] for r in conn.execute(query)]


def fetch_mongo(uri: str, db: str, collection: str) -> list[str]:
    """Tous les documents d'une collection MongoDB, en JSON (les dates deviennent du texte ISO)."""
    from pymongo import MongoClient
    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    try:
        docs = client[db][collection].find({}, {"_id": 0})
        return [json.dumps(d, default=str, ensure_ascii=False) for d in docs]
    finally:
        client.close()


def to_raw(spark: SparkSession, source: str, entity: str, payloads: list[str],
           batch_id: str, now: datetime) -> DataFrame:
    """Ajoute les colonnes de traçabilité : quel lot, quand, quel jour (partition)."""
    df = spark.createDataFrame([(source, entity, p) for p in payloads], RAW_SCHEMA)
    return with_metadata(df, batch_id, now)


def with_metadata(df: DataFrame, batch_id: str, now: datetime) -> DataFrame:
    return (df.withColumn("_batch_id", F.lit(batch_id))
              .withColumn("_ingested_at", F.lit(now).cast("timestamp"))
              .withColumn("_ingest_date", F.lit(now.date()).cast("date")))


def read_reviews(spark: SparkSession, directory: str) -> DataFrame:
    """Les avis clients Sephora (fichiers CSV Kaggle). Tout est lu en texte : aucune conversion en raw.

    multiLine : un avis peut contenir des retours à la ligne entre guillemets.
    """
    df = (spark.read.option("header", True).option("multiLine", True)
          .option("quote", '"').option("escape", '"')
          .option("inferSchema", False)                       # pas de devinette de type en raw
          .csv(f"{directory}/reviews_*.csv"))
    df = df.withColumnRenamed("_c0", "row_number")             # 1re colonne sans nom dans le fichier
    return df.withColumn("_source_file", F.col("_metadata.file_name"))


def kafka_to_raw(df: DataFrame) -> DataFrame:
    """Messages Kafka -> zone raw : le message brut + sa position exacte dans Kafka (topic, partition, offset)."""
    return (df.select(
                F.col("topic"),
                F.col("key").cast("string").alias("key"),
                F.col("value").cast("string").alias("payload"),       # l'événement JSON, intact
                F.col("partition"),
                F.col("offset"),
                F.col("timestamp").alias("kafka_timestamp"))
              .withColumn("_ingested_at", F.current_timestamp())
              .withColumn("_ingest_date", F.to_date("kafka_timestamp")))
