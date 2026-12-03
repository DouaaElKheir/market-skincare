#!/bin/bash
# =====================================================================
# Démo temps réel pour le jury : chiffres en direct, panne volontaire de Spark, reprise sans perte.
# Usage : bash scripts/demo_temps_reel.sh
# =====================================================================
GW=http://localhost:8080/api/v1
PWD_DEMO=$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)
login() {
  curl -s -X POST "$GW/auth/login" -H "Content-Type: application/json" \
       -d "{\"email\": \"$1\", \"password\": \"$PWD_DEMO\"}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
}
ANALYST=$(login analyst@market.test)
ADMIN=$(login admin@market.test)

resume() {
  curl -s "$GW/dashboard/summary" -H "Authorization: Bearer $ANALYST" | python3 -c "
import sys, json; d = json.load(sys.stdin)
f = d['freshness_seconds']
print(f\"   commandes du jour : {d['orders_total']}  (payées {d['orders_paid']}, refusées {d['orders_failed']}, annulées {d['orders_cancelled']})\")
print(f\"   chiffre d'affaires : {d['revenue_cents']/100:,.2f} €   panier moyen : {d['avg_basket_cents']/100:.2f} €   fraîcheur : {f:.0f} s\" if f is not None else '   (pas encore de données)')"
}

commandes() {   # $1 commandes à la suite
  for i in $(seq 1 "$1"); do
    curl -s -o /dev/null -X POST "$GW/orders" -H "Authorization: Bearer $ADMIN" -H "Content-Type: application/json" \
         -d "{\"customer_id\": $(( RANDOM % 500 + 1 )), \"items\": [{\"product_id\": $(( RANDOM % 200 + 1 )), \"quantity\": 1}]}"
  done
}

verif() {       # compare la base (vérité) et le calcul de Spark depuis le début de la démo
  docker exec -i market-postgres psql -U market_admin -d market -t -A -F ' | ' -c "
    SELECT (SELECT COUNT(*) FROM orders.orders WHERE id > 5000 AND created_at >= TIMESTAMPTZ '$T0'
              AND status IN ('PAID','PAYMENT_FAILED','CANCELLED')) AS base,
           (SELECT COALESCE(SUM(orders_total),0) FROM analytics.kpi_window WHERE window_start >= TIMESTAMPTZ '$T0') AS spark;" \
  | awk -F' [|] ' '{ printf "   base PostgreSQL : %s commandes   |   calcul Spark : %s commandes   ->   écart = %d\n", $1, $2, $1-$2 }'
}

# On démarre au début d'une fenêtre de 30 s, pour comparer exactement les mêmes périodes
sleep $(( 30 - $(date +%s) % 30 )); T0=$(date -u +"%Y-%m-%d %H:%M:%S+00")

echo "=== 1. Situation de départ"; resume
echo; echo "=== 2. 20 commandes, Spark en marche"; commandes 20; sleep 12; resume

echo; echo "=== 3. PANNE : on arrête Spark, et 20 commandes arrivent pendant la panne"
docker stop market-streaming > /dev/null && echo "   (Spark arrêté)"
commandes 20; sleep 5; resume
echo "   -> les chiffres n'avancent plus, la fraîcheur augmente ; les commandes attendent dans Kafka (lag)"

echo; echo "=== 4. REPRISE : Spark redémarre depuis son checkpoint"
docker start market-streaming > /dev/null && echo "   (Spark redémarré, rattrapage du retard...)"
sleep 60; resume

echo; echo "=== 5. Vérification exactly-once (aucune perte, aucun doublon)"
verif
