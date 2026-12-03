"""Démo sécurité du lac : le compte consommateur peut lire consumption/, mais pas raw/ (données personnelles).

Usage : docker compose run --rm lakehouse python -m lake.check_access
"""
from minio import Minio
from minio.error import S3Error

from . import config
from .init_storage import endpoint


def try_read(client: Minio, key: str) -> str:
    try:
        client.get_object(config.BUCKET, key).read()
        return "AUTORISÉ"
    except S3Error as e:
        return f"REFUSÉ ({e.code})"


def main():
    host, secure = endpoint()
    accounts = {
        "pipeline   ": Minio(host, access_key=config.LAKE_ACCESS_KEY, secret_key=config.LAKE_SECRET_KEY, secure=secure),
        "consommateur": Minio(host, access_key=config.LAKE_READER_KEY, secret_key=config.LAKE_READER_SECRET, secure=secure),
    }
    print(f"{'Compte':14} {'raw/LISEZMOI.txt':28} consumption/LISEZMOI.txt")
    for name, client in accounts.items():
        print(f"{name:14} {try_read(client, 'raw/LISEZMOI.txt'):28} {try_read(client, 'consumption/LISEZMOI.txt')}")


if __name__ == "__main__":
    main()
