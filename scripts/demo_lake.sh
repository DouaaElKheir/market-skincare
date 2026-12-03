#!/bin/bash
# =====================================================================
# Démo Data Lake, partie A : sécurité des zones, ingestion batch + streaming, time travel.
# Usage : bash scripts/demo_lake.sh      (environ 3 minutes : chaque traitement Spark démarre en ~20 s)
# =====================================================================
GW=http://localhost:8080/api/v1
RUN="docker compose run --rm -T lakehouse python -m"
PWD_DEMO=$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)
ADMIN=$(curl -s -X POST "$GW/auth/login" -H "Content-Type: application/json" \
  -d "{\"email\": \"admin@market.test\", \"password\": \"$PWD_DEMO\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

echo "=== 1. Sécurité : qui peut lire quelle zone ?"
$RUN lake.check_access

echo; echo "=== 2. Ingestion batch n°1 : PostgreSQL + MongoDB + fichiers Kaggle -> zone raw"
$RUN lake.ingest_batch

echo; echo "=== 3. 5 nouvelles commandes passent par l'API"
for i in 1 2 3 4 5; do
  curl -s -o /dev/null -w "   commande -> HTTP %{http_code}\n" -X POST "$GW/orders" -H "Authorization: Bearer $ADMIN" \
       -H "Content-Type: application/json" \
       -d "{\"customer_id\": $(( RANDOM % 500 + 1 )), \"items\": [{\"product_id\": $(( RANDOM % 200 + 1 )), \"quantity\": 1}]}"
done

echo; echo "=== 4. Ingestion batch n°2 : la photo du jour est remplacée, l'ancienne reste dans l'historique"
$RUN lake.ingest_batch

echo; echo "=== 5. Time travel sur les commandes : chaque version de la table est encore lisible"
$RUN lake.time_travel raw/postgres/orders_orders

echo; echo "=== 6. Le contenu du lac (les événements Kafka arrivent en continu dans raw/kafka/events)"
$RUN lake.inspect_lake
