"""Vue d'ensemble du lac : pour chaque zone, les tables Delta, le nombre de fichiers et la taille.

Usage : docker compose run --rm lakehouse python -m lake.inspect_lake
"""
from collections import defaultdict

from minio import Minio

from . import config
from .init_storage import endpoint


def summarize(object_names_sizes):
    """{(zone, table): [fichiers, octets]} à partir des chemins d'objets (ex. raw/postgres/orders_orders/...)."""
    tables = defaultdict(lambda: [0, 0])
    for name, size in object_names_sizes:
        parts = name.split("/")
        if parts[0] not in config.ZONES or len(parts) < 3:
            continue
        # la table = les dossiers avant le 1er dossier de partition (x=y) ou avant _delta_log / le fichier
        depth = next((i for i, p in enumerate(parts[1:], 1) if "=" in p or p == "_delta_log" or "." in p), len(parts) - 1)
        key = (parts[0], "/".join(parts[1:depth]))
        tables[key][0] += 1
        tables[key][1] += size
    return dict(tables)


def main():
    host, secure = endpoint()
    client = Minio(host, access_key=config.LAKE_ACCESS_KEY, secret_key=config.LAKE_SECRET_KEY, secure=secure)
    objs = [(o.object_name, o.size) for o in client.list_objects(config.BUCKET, recursive=True)]
    tables = summarize(objs)
    print(f"{'Zone':12} {'Table':32} {'Fichiers':>9} {'Taille':>10}")
    for zone in config.ZONES:
        rows = sorted((t, v) for (z, t), v in tables.items() if z == zone and t)
        if not rows:
            print(f"{zone:12} {'(vide)':32}")
        for t, (n, size) in rows:
            print(f"{zone:12} {t:32} {n:>9} {size / 1024 / 1024:>8.2f} Mo")


if __name__ == "__main__":
    main()
