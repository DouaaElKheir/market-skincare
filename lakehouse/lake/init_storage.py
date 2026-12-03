"""Prépare MinIO : le bucket du lac, ses 5 zones, et deux comptes aux droits limités.

Usage : service lake-init (s'exécute une fois au démarrage, puis s'arrête).
Le compte administrateur (MINIO_ROOT_USER) ne sert qu'ici ; les pipelines utilisent un compte à droits réduits.
"""
import io
import time
from urllib.parse import urlparse

from minio import Minio
from minio.credentials import StaticProvider
from minio.minioadmin import MinioAdmin

from . import config

ZONE_RULES = {
    "raw": "Donnée brute, telle que reçue des sources (PostgreSQL, MongoDB, Kafka, fichiers). Jamais modifiée. Accès : pipelines uniquement (données personnelles en clair).",
    "staging": "Donnée typée, dédoublonnée, contrôlée. Emails clients pseudonymisés. Les lignes en erreur partent en quarantaine.",
    "curated": "Donnée métier fiable : tables jointes (commandes + produits + clients), prêtes à être analysées.",
    "consumption": "Indicateurs prêts à afficher (ventes, remplissage des entrepôts...). Seule zone lisible par les consommateurs.",
    "quarantine": "Lignes rejetées par les contrôles qualité, avec la raison du rejet. À corriger puis rejouer.",
}

B = config.BUCKET
POLICIES = {
    # Pipelines : tout le bucket du lac, et rien d'autre sur le serveur
    "lake-pipeline": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:*"], "Resource": [f"arn:aws:s3:::{B}", f"arn:aws:s3:::{B}/*"]}]},
    # Consommateurs (tableaux de bord, analystes) : lecture seule, et seulement la zone consumption
    "lake-consumer": {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetBucketLocation"], "Resource": [f"arn:aws:s3:::{B}"]},
        {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": [f"arn:aws:s3:::{B}"],
         "Condition": {"StringLike": {"s3:prefix": ["consumption", "consumption/*"]}}},
        {"Effect": "Allow", "Action": ["s3:GetObject"], "Resource": [f"arn:aws:s3:::{B}/consumption/*"]}]},
}


def endpoint() -> tuple[str, bool]:
    u = urlparse(config.S3_ENDPOINT)
    return u.netloc, u.scheme == "https"


def wait_for_minio(client: Minio, tries: int = 30) -> None:
    for i in range(tries):
        try:
            client.list_buckets()
            return
        except Exception as e:                      # MinIO pas encore prêt : on attend
            print(f"   MinIO pas prêt ({type(e).__name__}), nouvel essai dans 2 s...")
            time.sleep(2)
    raise SystemExit("MinIO injoignable")


def main():
    host, secure = endpoint()
    admin_creds = dict(access_key=config.MINIO_ROOT_USER, secret_key=config.MINIO_ROOT_PASSWORD, secure=secure)
    client = Minio(host, **admin_creds)
    wait_for_minio(client)

    # 1. Le bucket et ses zones (un petit fichier LISEZMOI par zone, pour qu'elles apparaissent dans la console)
    if not client.bucket_exists(B):
        client.make_bucket(B)
    for zone, rule in ZONE_RULES.items():
        data = f"Zone {zone}\n\n{rule}\n".encode()
        client.put_object(B, f"{zone}/LISEZMOI.txt", io.BytesIO(data), len(data), content_type="text/plain")
    print(f"Bucket {B} : zones {', '.join(ZONE_RULES)}")

    # 2. Les droits : une politique par usage, un compte par usage (principe du moindre privilège)
    admin = MinioAdmin(endpoint=host, credentials=StaticProvider(config.MINIO_ROOT_USER, config.MINIO_ROOT_PASSWORD),
                       secure=secure)
    for name, policy in POLICIES.items():
        admin.policy_add(name, policy=policy)
    for key, secret, policy in [(config.LAKE_ACCESS_KEY, config.LAKE_SECRET_KEY, "lake-pipeline"),
                                (config.LAKE_READER_KEY, config.LAKE_READER_SECRET, "lake-consumer")]:
        admin.user_add(key, secret)
        try:
            admin.attach_policy([policy], user=key)
        except Exception as e:                      # déjà attachée lors d'un démarrage précédent : rien à faire
            if "already" not in str(e).lower():
                raise
        print(f"Compte {key} -> politique {policy}")
    print("MinIO prêt.")


if __name__ == "__main__":
    main()
