"""Ingestion BATCH vers la zone raw : PostgreSQL, MongoDB et fichiers Kaggle.

Usage : docker compose run --rm lakehouse python -m lake.ingest_batch [--force-files]
"""
import sys
import time
import uuid
from datetime import datetime, timezone

from . import config, storage
from .extract import fetch_mongo, fetch_postgres, read_reviews, to_raw, with_metadata
from .spark import get_spark


def raw_path_for(table: str) -> str:
    return config.path("raw", "postgres", table.replace(".", "_"))    # orders.orders -> raw/postgres/orders_orders


def main(argv=None, spark=None) -> dict:
    argv = argv if argv is not None else sys.argv[1:]
    own_spark = spark is None                       # appelé seul : on crée Spark ; appelé par le pipeline : on réutilise le sien
    spark = spark or get_spark("lake-ingest-batch")
    batch_id, now = str(uuid.uuid4()), datetime.now(timezone.utc)
    report = {}
    print(f"Lot {batch_id} — {now:%Y-%m-%d %H:%M:%S} UTC")

    # 1. PostgreSQL : une photo par jour de chaque table (relancer le même jour la remplace)
    for table in config.POSTGRES_TABLES:
        t0 = time.time()
        df = to_raw(spark, "postgres", table, fetch_postgres(config.DATABASE_URL, table), batch_id, now)
        report[f"postgres/{table}"] = (storage.write_snapshot(df, raw_path_for(table)), time.time() - t0)

    # 2. MongoDB : le catalogue produits
    t0 = time.time()
    df = to_raw(spark, "mongo", "catalog", fetch_mongo(config.MONGO_URI, config.MONGO_DB, "catalog"), batch_id, now)
    report["mongo/catalog"] = (storage.write_snapshot(df, config.path("raw", "mongo", "catalog")), time.time() - t0)

    # 3. Fichiers Kaggle (avis clients) : ils ne changent pas, on ne les charge qu'une fois
    target = config.path("raw", "files", "reviews")
    if storage.exists(spark, target) and "--force-files" not in argv:
        print("   avis Kaggle déjà dans le lac : ignorés (--force-files pour recharger)")
    else:
        t0 = time.time()
        try:
            df = with_metadata(read_reviews(spark, config.KAGGLE_DIR), batch_id, now)
            report["files/reviews"] = (storage.write_snapshot(df, target), time.time() - t0)
        except Exception as e:                       # dossier vide : le reste du lac reste utilisable
            print(f"   avis Kaggle non chargés ({type(e).__name__}) : mets les reviews_*.csv dans data/kaggle/")

    print(f"\n{'Source':32} {'Lignes':>9} {'Durée':>8}")
    for name, (rows, secs) in report.items():
        print(f"{name:32} {rows:>9} {secs:>7.1f}s")
    if own_spark:
        spark.stop()
    return report


if __name__ == "__main__":
    main()
