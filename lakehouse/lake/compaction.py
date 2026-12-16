"""Compaction Delta (OPTIMIZE) de raw/kafka/events, avec mesure AVANT / APRÈS.

Le problème : le flux Kafka -> lac écrit un petit fichier par partition à chaque micro-lot (toutes les 30 s),
soit des milliers de fichiers par jour. Lire la table (étape staging) coûte alors surtout... l'ouverture des fichiers.
La solution : OPTIMIZE regroupe ces petits fichiers en quelques gros fichiers (cible 1 Go par défaut).
Les anciens fichiers restent dans l'historique Delta (time travel) : rien n'est perdu.

Usage (mesure) :
  docker compose stop lake-stream                        # UN SEUL programme écrit dans une table Delta sur S3
  docker compose run --rm lakehouse python -m lake.compaction
  docker compose start lake-stream
En production, c'est le service lake-stream lui-même (seul écrivain de la table) qui compacte, toutes les heures.
"""
import statistics
import sys
import time
from datetime import datetime, timezone

from . import config
from .spark import get_spark

TABLE = config.path("raw", "kafka", "events")


def stats(spark, path=TABLE) -> dict:
    from delta.tables import DeltaTable
    d = DeltaTable.forPath(spark, path).detail().collect()[0]
    n = d["numFiles"] or 0
    return {"fichiers": n, "taille_mo": round((d["sizeInBytes"] or 0) / 1e6, 2),
            "taille_moyenne_ko": round((d["sizeInBytes"] or 0) / n / 1e3, 1) if n else 0}


def lecture(spark, path=TABLE, n=5) -> dict:
    """Ce que fait l'étape staging : lire tous les clics et les compter par jour."""
    t = []
    for _ in range(n):
        t0 = time.perf_counter()
        rows = (spark.read.format("delta").load(path).where("topic = 'clicks'")
                .groupBy("_ingest_date").count().collect())
        t.append(time.perf_counter() - t0)
    return {"premiere_s": round(t[0], 2), "mediane_s": round(statistics.median(t[1:] or t), 2),
            "lignes": sum(r["count"] for r in rows)}


def compact(spark, path=TABLE) -> dict:
    """OPTIMIZE : regroupe les petits fichiers. Renvoie le nombre de fichiers retirés / ajoutés."""
    from delta.tables import DeltaTable
    t0 = time.perf_counter()
    m = DeltaTable.forPath(spark, path).optimize().executeCompaction().collect()[0]["metrics"]
    return {"retires": m["numFilesRemoved"], "ajoutes": m["numFilesAdded"], "duree_s": round(time.perf_counter() - t0, 1)}


def last_write_age_s(spark, path=TABLE) -> float:
    from delta.tables import DeltaTable
    ts = DeltaTable.forPath(spark, path).history(1).collect()[0]["timestamp"]
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).total_seconds()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    spark = get_spark("lake-compaction")
    age = last_write_age_s(spark)
    if age < 90 and "--force" not in argv:
        sys.exit(f"La table a été écrite il y a {age:.0f} s : arrêtez d'abord le flux (docker compose stop lake-stream). "
                 "Sur S3, deux programmes ne doivent pas écrire dans la même table Delta en même temps.")
    print(f"Table : {TABLE}")
    avant = {**stats(spark), **lecture(spark)}
    print(f"AVANT : {avant}")
    c = compact(spark)
    print(f"OPTIMIZE : {c['retires']} fichiers regroupés en {c['ajoutes']} ({c['duree_s']} s)")
    apres = {**stats(spark), **lecture(spark)}
    print(f"APRÈS : {apres}")
    assert apres["lignes"] == avant["lignes"], "la compaction ne doit perdre aucune ligne"
    gain = lambda k: f"{avant[k] / apres[k]:.1f}" if apres[k] else "—"
    print("\n=== Data Lake : compaction Delta de raw/kafka/events (médiane de 4 lectures après une première lecture) ===")
    print("indicateur | avant | après | gain ×")
    print(f"nombre de fichiers | {avant['fichiers']} | {apres['fichiers']} | {gain('fichiers')}")
    print(f"taille moyenne d'un fichier (Ko) | {avant['taille_moyenne_ko']} | {apres['taille_moyenne_ko']} | —")
    print(f"première lecture des clics (s) | {avant['premiere_s']} | {apres['premiere_s']} | {gain('premiere_s')}")
    print(f"lecture des clics, médiane (s) | {avant['mediane_s']} | {apres['mediane_s']} | {gain('mediane_s')}")
    print(f"lignes lues | {avant['lignes']} | {apres['lignes']} | identiques")
    spark.stop()


if __name__ == "__main__":
    main()
