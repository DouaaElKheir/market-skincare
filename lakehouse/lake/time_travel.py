"""Démo time travel (Delta Lake) : l'historique d'une table et son contenu à chaque version.

Usage :
  docker compose run --rm lakehouse python -m lake.time_travel                         # raw/postgres/orders_orders
  docker compose run --rm lakehouse python -m lake.time_travel raw/kafka/events
  docker compose run --rm lakehouse python -m lake.time_travel raw/postgres/orders_orders --restore 0
"""
import sys

from . import config, storage
from .spark import get_spark


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    table = next((a for a in argv if not a.startswith("--") and not a.isdigit()), "raw/postgres/orders_orders")
    zone, *parts = table.split("/")
    path = config.path(zone, *parts)
    spark = get_spark("lake-time-travel")
    from delta.tables import DeltaTable

    print(f"=== Historique de {table}  (chaque écriture = une version)")
    hist = (DeltaTable.forPath(spark, path).history()
            .select("version", "timestamp", "operation", "operationParameters", "operationMetrics")
            .orderBy("version").collect())
    for h in hist:
        rows = (h.operationMetrics or {}).get("numOutputRows", "?")
        where = (h.operationParameters or {}).get("predicate", "")
        print(f"   v{h.version:<3} {h.timestamp:%Y-%m-%d %H:%M:%S}  {h.operation:<18} lignes écrites : {rows:>6}  {where}")

    print("\n=== Nombre de lignes à chaque version (VERSION AS OF)")
    for h in hist[-5:]:
        print(f"   v{h.version:<3} : {storage.read(spark, path, version=h.version).count():>7} lignes")

    if "--restore" in argv:
        v = int(argv[argv.index("--restore") + 1])
        spark.sql(f"RESTORE TABLE delta.`{path}` TO VERSION AS OF {v}")
        print(f"\n=== RESTORE : la table revient à la version {v} (une nouvelle version est créée, rien n'est effacé)")
        print(f"   maintenant : {storage.read(spark, path).count()} lignes")
    spark.stop()


if __name__ == "__main__":
    main()
