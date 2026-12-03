#!/bin/bash
# =====================================================================
# Démo sécurité pour le jury — tout passe par la gateway (localhost:8080)
# Usage : bash scripts/demo_securite.sh
# =====================================================================
GW=http://localhost:8080/api/v1
PWD_DEMO=$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)
BODY='{"customer_id": 1, "items": [{"product_id": 7, "quantity": 1}]}'

login() {
  curl -s -X POST "$GW/auth/login" -H "Content-Type: application/json" \
       -d "{\"email\": \"$1\", \"password\": \"$PWD_DEMO\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
}

code() { curl -s -o /dev/null -w "%{http_code}" "$@"; }

echo "1) Créer une commande SANS jeton                -> $(code -X POST "$GW/orders" -H 'Content-Type: application/json' -d "$BODY")   (attendu : 401)"
echo "2) Avec un jeton falsifié                       -> $(code -X POST "$GW/orders" -H 'Authorization: Bearer faux.jeton.ici' -H 'Content-Type: application/json' -d "$BODY")   (attendu : 401)"

ANALYST=$(login analyst@market.test)
ADMIN=$(login admin@market.test)

echo "3) analyst crée une commande                    -> $(code -X POST "$GW/orders" -H "Authorization: Bearer $ANALYST" -H 'Content-Type: application/json' -d "$BODY")   (attendu : 403)"
echo "4) analyst LIT les commandes                    -> $(code "$GW/orders?limit=3" -H "Authorization: Bearer $ANALYST")   (attendu : 200)"
echo "5) admin crée la même commande                  -> $(code -X POST "$GW/orders" -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' -d "$BODY")   (attendu : 201)"

echo "6) Limite d'appels : 200 requêtes envoyées EN PARALLÈLE (50 à la fois)..."
seq 1 200 | xargs -P 50 -I{} curl -s -o /dev/null -w "%{http_code}\n" "$GW/orders?limit=1" -H "Authorization: Bearer $ADMIN" | sort | uniq -c
echo "   (attendu : une partie en 200, le reste en 429 = Too Many Requests)"
