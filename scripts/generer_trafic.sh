#!/bin/bash
# =====================================================================
# Génère du trafic réaliste pour remplir les graphiques Grafana
# Usage : bash scripts/generer_trafic.sh [durée en secondes]   (par défaut : 120 s)
# Pendant qu'il tourne : docker stop market-inventory, regarder Grafana, puis docker start market-inventory
# =====================================================================
GW=http://localhost:8080/api/v1
DUREE=${1:-120}
PWD_DEMO=$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)
login() {
  curl -s -X POST "$GW/auth/login" -H "Content-Type: application/json" \
       -d "{\"email\": \"$1\", \"password\": \"$PWD_DEMO\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
}
ADMIN=$(login admin@market.test)
ANALYST=$(login analyst@market.test)
FIN=$(( $(date +%s) + DUREE ))
n=0
echo "Trafic pendant ${DUREE} s... (Ctrl+C pour arrêter)"
while [ "$(date +%s)" -lt "$FIN" ]; do
  PID=$(( RANDOM % 200 + 1 ))
  QTY=$(( RANDOM % 4 + 1 ))
  CLIENT=$(( RANDOM % 500 + 1 ))
  # une commande (PAID, PAYMENT_FAILED ou CANCELLED selon le prix et le stock)
  curl -s -o /dev/null -X POST "$GW/orders" -H "Authorization: Bearer $ADMIN" -H "Content-Type: application/json" \
       -d "{\"customer_id\": $CLIENT, \"items\": [{\"product_id\": $PID, \"quantity\": $QTY}]}" &
  # des lectures (analyste)
  curl -s -o /dev/null "$GW/orders?limit=10" -H "Authorization: Bearer $ANALYST" &
  curl -s -o /dev/null "$GW/warehouses" -H "Authorization: Bearer $ANALYST" &
  # quelques refus volontaires (401 et 403) pour le panneau sécurité
  if [ $(( n % 10 )) -eq 0 ]; then
    curl -s -o /dev/null "$GW/orders"
    curl -s -o /dev/null -X POST "$GW/orders" -H "Authorization: Bearer $ANALYST" -H "Content-Type: application/json" -d '{}'
  fi
  n=$((n + 1))
  sleep 0.3
done
wait
echo "Terminé : $n cycles envoyés."
