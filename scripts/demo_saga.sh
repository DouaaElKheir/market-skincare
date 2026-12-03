#!/bin/bash
# =====================================================================
# Démo Saga + résilience pour le jury — tout passe par la gateway (localhost:8080)
# Usage : bash scripts/demo_saga.sh [product_id]      (par défaut : produit 7)
# =====================================================================
GW=http://localhost:8080/api/v1
PID=${1:-7}
PWD_DEMO=$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)
TOKEN=$(curl -s -X POST "$GW/auth/login" -H "Content-Type: application/json" \
        -d "{\"email\": \"admin@market.test\", \"password\": \"$PWD_DEMO\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")
H="Authorization: Bearer $TOKEN"

stock() { curl -s "$GW/inventory/$PID" -H "$H" | python3 -c "import sys,json; d=json.load(sys.stdin); print(f\"quantity={d['quantity']}  reserved={d['reserved']}  available={d['available']}\")"; }
order() { curl -s -X POST "$GW/orders" -H "$H" -H "Content-Type: application/json" \
          -d "{\"customer_id\": 1, \"items\": [{\"product_id\": $PID, \"quantity\": $1}]}" \
          | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('status') or d.get('detail'), '| total :', d.get('total_cents','-'), 'centimes')"; }

# On s'assure qu'il y a assez de stock pour la démo
curl -s -o /dev/null -X PUT "$GW/inventory/$PID" -H "$H" -H "Content-Type: application/json" -d '{"quantity": 100}'

echo "=== A. Commande normale (1 unité) : paiement accepté ==="
echo "Stock avant : $(stock)"
echo "Commande    : $(order 1)"
echo "Stock après : $(stock)      <- quantity a baissé de 1 : le stock est sorti"
echo
echo "=== B. Commande trop chère (20 unités, > 200 €) : paiement refusé -> compensation ==="
echo "Stock avant : $(stock)"
echo "Commande    : $(order 20)"
echo "Stock après : $(stock)      <- identique : la réservation a été rendue (Saga)"
echo
echo "=== C. Panne du service Stock : circuit breaker ==="
docker stop market-inventory > /dev/null && echo "(service Stock arrêté)"
for i in 1 2 3 4; do
  start=$(python3 -c "import time; print(time.time())")
  r=$(order 1)
  ms=$(python3 -c "import time; print(int((time.time()-$start)*1000))")
  echo "Commande $i : $r  (${ms} ms)"
done
echo "État des disjoncteurs : $(curl -s http://localhost:8004/health | python3 -c "import sys,json; print(json.load(sys.stdin)['circuit_breakers'])")"
docker start market-inventory > /dev/null && echo "(service Stock redémarré, attente de 12 s pour la refermeture du circuit...)"
sleep 12
echo "Commande après redémarrage : $(order 1)"
echo "État des disjoncteurs : $(curl -s http://localhost:8004/health | python3 -c "import sys,json; print(json.load(sys.stdin)['circuit_breakers'])")"
