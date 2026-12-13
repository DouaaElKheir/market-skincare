#!/bin/bash
# =====================================================================
# Démarrer seulement ce dont on a besoin (le Mac n'a que 8 Go de mémoire).
# Usage : bash scripts/demarrer.sh <groupe>    (plusieurs groupes possibles : base temps-reel)
#   base       bases + 5 microservices + gateway            (volets 1 et 3)
#   obs        + Prometheus, Grafana, Jaeger                 (observabilité)
#   temps-reel + Kafka, simulateur, Spark Streaming, Analytics (volet 4)
#   lac        + MinIO et le flux Kafka -> lac                (volet 2)
#   outils     + pgAdmin, Mongo Express, Kafka UI             (interfaces d'admin)
#   tout       tout (attention à la mémoire)
# Tout arrêter sans rien effacer : docker compose stop
# =====================================================================
# (fonction et non tableau associatif : le bash du Mac est trop ancien pour « declare -A »)
groupe() {
  case "$1" in
    base)       echo "postgres mongo auth-service catalog-service inventory-service payments-service orders-service gateway web" ;;
    obs)        echo "prometheus grafana jaeger pushgateway" ;;
    temps-reel) echo "kafka kafka-init simulator streaming analytics-service" ;;
    lac)        echo "minio lake-init lake-stream lake-pipeline pushgateway kafka kafka-init" ;;
    outils)     echo "pgadmin mongo-express kafka-ui" ;;
  esac
}
[ $# -eq 0 ] && { sed -n 3,12p "$0"; exit 1; }
if [ "$1" = "tout" ]; then docker compose up -d; exit; fi
S=""
for g in "$@"; do
  [ -z "$(groupe "$g")" ] && { echo "Groupe inconnu : $g"; exit 1; }
  S="$S $(groupe "$g")"
done
docker compose up -d $S
echo; docker ps --format "table {{.Names}}\t{{.Status}}"
