#!/bin/bash
# =====================================================================
# Crée la base de test (schéma + données) avec NOS scripts SQL, comme au premier démarrage de Docker.
# Utilisé par le pipeline CI (GitHub Actions). Mots de passe de test uniquement (« changeme »).
# Usage : PGHOST=localhost PGUSER=market_admin PGPASSWORD=... bash scripts/ci_init_db.sh
# =====================================================================
set -e
export ORDERS_DB_PASSWORD=changeme INVENTORY_DB_PASSWORD=changeme PAYMENTS_DB_PASSWORD=changeme \
       AUTH_DB_PASSWORD=changeme ANALYTICS_DB_PASSWORD=changeme LAKE_DB_PASSWORD=changeme
for f in db/postgres/0*.sql; do
  echo "--> $f"
  psql -q -v ON_ERROR_STOP=1 -d "${PGDATABASE:-market}" -f "$f"
done
echo "Base de test prête."
