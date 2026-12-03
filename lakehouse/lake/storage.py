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
