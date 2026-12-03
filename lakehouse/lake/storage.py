"""Lecture / écriture des tables du lac. Un seul endroit sait si on écrit en Delta (production) ou en Parquet (tests)."""
from pyspark.sql import DataFrame, SparkSession

from . import config


def exists(spark: SparkSession, path: str) -> bool:
    if config.LAKE_FORMAT == "delta":
        from delta.tables import DeltaTable
        return DeltaTable.isDeltaTable(spark, path)
    jvm = spark.sparkContext._jvm
    p = jvm.org.apache.hadoop.fs.Path(path)
    return p.getFileSystem(spark.sparkContext._jsc.hadoopConfiguration()).exists(p)


def read(spark: SparkSession, path: str, version: int | None = None) -> DataFrame:
    r = spark.read.format(config.LAKE_FORMAT)
    if version is not None:                      # time travel : lire la table telle qu'elle était à la version N
        r = r.option("versionAsOf", version)
    return r.load(path)


def write_snapshot(df: DataFrame, path: str, day_col: str = "_ingest_date") -> int:
    """Écrit la photo du jour d'une source.

    Relancer le même jour REMPLACE la photo du jour (pas de doublon) ; un autre jour l'ajoute à côté.
    En Delta, chaque écriture crée une nouvelle version : l'ancienne reste lisible (time travel).
    """
    n = df.count()
    if n == 0:
        return 0
    days = [r[0] for r in df.select(day_col).distinct().collect()]
    assert len(days) == 1, f"une photo = un seul jour, reçu {days}"
    w = df.write.format(config.LAKE_FORMAT).partitionBy(day_col)
    if config.LAKE_FORMAT == "delta" and exists(df.sparkSession, path):
        # replaceWhere : on ne remplace QUE la partition du jour, le reste de l'historique est intact
        w = w.mode("overwrite").option("replaceWhere", f"{day_col} = '{days[0]}'")
    else:
        # Parquet (tests) : partitionOverwriteMode=dynamic fait la même chose (seules les partitions écrites sont remplacées)
        w = w.mode("overwrite")
    w.save(path)
    return n


def overwrite(df: DataFrame, path: str) -> int:
    """Remplace tout le contenu (zones staging/curated/consumption = l'état actuel).
    En Delta, l'ancien contenu reste lisible dans l'historique (time travel)."""
    n = df.count()
    w = df.write.format(config.LAKE_FORMAT).mode("overwrite")
    if config.LAKE_FORMAT == "delta":
        w = w.option("overwriteSchema", "true")         # on accepte qu'une colonne soit ajoutée d'une version à l'autre
    w.save(path)
    return n


def append(df: DataFrame, path: str, partition_by: str | None = None) -> int:
    n = df.count()
    if n:
        w = df.write.format(config.LAKE_FORMAT).mode("append")
        if partition_by:
            w = w.partitionBy(partition_by)
        w.save(path)
    return n


def merge(df: DataFrame, path: str, keys: list[str]) -> int:
    """UPSERT : met à jour les lignes dont la clé existe déjà, ajoute les autres. Relancer = aucun doublon.
    Delta : vraie commande MERGE. Parquet (tests) : union + dédoublonnage + réécriture."""
    spark = df.sparkSession
    if not exists(spark, path):
        return overwrite(df, path)
    if config.LAKE_FORMAT == "delta":
        from delta.tables import DeltaTable
        cond = " AND ".join(f"t.{k} = s.{k}" for k in keys)
        (DeltaTable.forPath(spark, path).alias("t").merge(df.alias("s"), cond)
         .whenMatchedUpdateAll().whenNotMatchedInsertAll().execute())
    else:
        old = read(spark, path)
        combined = df.unionByName(old.join(df.select(*keys), keys, "left_anti"))
        combined = spark.createDataFrame(combined.collect(), combined.schema)   # tests : on matérialise avant de réécrire
        combined.write.format("parquet").mode("overwrite").save(path)
    return read(spark, path).count()


def put_text(relative_path: str, text: str, content_type: str = "text/plain") -> str:
    """Écrit un petit fichier texte dans le lac (catalogue). MinIO en production, dossier local en test."""
    full = f"{config.LAKE_ROOT.rstrip('/')}/{relative_path}"
    data = text.encode()
    if config.LAKE_ROOT.startswith("s3a://"):
        import io
        from minio import Minio
        from urllib.parse import urlparse
        u = urlparse(config.S3_ENDPOINT)
        Minio(u.netloc, access_key=config.LAKE_ACCESS_KEY, secret_key=config.LAKE_SECRET_KEY,
              secure=u.scheme == "https").put_object(config.BUCKET, relative_path, io.BytesIO(data), len(data),
                                                     content_type=content_type)
    else:
        import pathlib
        p = pathlib.Path(full)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return full
