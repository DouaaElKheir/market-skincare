"""Création de la session Spark : Delta Lake + accès S3 (MinIO) en production, simple session locale en test."""
import os

from pyspark.sql import SparkSession

from . import config


def get_spark(app_name: str, kafka: bool = False) -> SparkSession:
    b = (SparkSession.builder.appName(app_name)
         # 2 cœurs seulement : sur un portable, 8 tâches en parallèle saturent la mémoire de Docker
         .master(os.getenv("SPARK_MASTER", "local[2]"))
         .config("spark.sql.session.timeZone", "UTC")
         .config("spark.sql.shuffle.partitions", "4")          # petits volumes : 4 partitions suffisent (200 par défaut)
         .config("spark.driver.memory", os.getenv("SPARK_DRIVER_MEMORY", "1g")))

    if config.LAKE_FORMAT != "delta":
        # Parquet (tests) : un overwrite ne remplace que les partitions écrites (Delta utilise replaceWhere)
        b = b.config("spark.sql.sources.partitionOverwriteMode", "dynamic")
    else:
        packages = [config.DELTA_PACKAGE, config.HADOOP_AWS_PACKAGE] + ([config.KAFKA_PACKAGE] if kafka else [])
        b = (b.config("spark.jars.packages", ",".join(packages))
              .config("spark.jars.ivy", config.IVY_DIR)
              # Active Delta : la commande SQL « VERSION AS OF », DESCRIBE HISTORY, MERGE...
              .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
              .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
              # s3a = le connecteur S3 de Hadoop, pointé sur MinIO
              .config("spark.hadoop.fs.s3a.endpoint", config.S3_ENDPOINT)
              .config("spark.hadoop.fs.s3a.access.key", config.LAKE_ACCESS_KEY)
              .config("spark.hadoop.fs.s3a.secret.key", config.LAKE_SECRET_KEY)
              .config("spark.hadoop.fs.s3a.endpoint.region", "us-east-1")   # MinIO ignore la région, le SDK AWS l'exige
              .config("spark.hadoop.fs.s3a.path.style.access", "true")       # MinIO : http://minio:9000/bucket/...
              .config("spark.hadoop.fs.s3a.connection.ssl.enabled", "false")
              .config("spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem")
              .config("spark.hadoop.fs.s3a.aws.credentials.provider",
                      "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider"))

    spark = b.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark
