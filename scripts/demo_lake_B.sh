#!/bin/bash
# =====================================================================
# Démo Data Lake, partie B : qualité + quarantaine, pseudonymisation, curated, consumption, catalogue.
# Usage : bash scripts/demo_lake_B.sh      (environ 3 minutes)
# =====================================================================
RUN="docker compose run --rm -T lakehouse python -m"
FILTRE='^\s+at |^\s+\.\.\. |SLF4J|ivy|:: |found |confs|artifacts|---|WARN|Setting default|To adjust|Using Spark'

# Un seul programme doit écrire dans une table Delta à la fois : on met en pause le passage automatique
docker compose stop lake-pipeline >/dev/null 2>&1

echo "=== 1. Le pipeline complet : raw -> staging -> curated -> consumption -> catalogue"
$RUN lake.pipeline 2>&1 | grep -v -E "$FILTRE"

echo; echo "=== 2. Ce qu'il y a dans les zones"
$RUN lake.show 2>&1 | grep -v -E "$FILTRE"

echo; echo "=== 3. Le catalogue des données (lisible par le compte consommateur)"
$RUN lake.check_access 2>&1 | tail -3
docker compose run --rm -T lakehouse python -c "
from minio import Minio; from lake import config; from lake.init_storage import endpoint
h, s = endpoint(); c = Minio(h, access_key=config.LAKE_READER_KEY, secret_key=config.LAKE_READER_SECRET, secure=s)
print(c.get_object(config.BUCKET, 'consumption/catalogue/catalogue.md').read().decode()[:1500])"

echo; echo "=== 4. Grafana (http://localhost:3000), partie « Data Lake » : passage du pipeline, remplissage, qualité"
docker compose start lake-pipeline >/dev/null 2>&1
echo "   (le passage automatique toutes les 10 min est relancé)"
