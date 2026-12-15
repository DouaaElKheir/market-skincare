# ADR-007 — Observabilité : métriques, traces, journaux et alertes

**Statut :** accepté — décembre 2026 · **Volet :** 3 (Plateforme & API)

## Contexte
Avec une dizaine de services, une requête lente ou une panne peut venir de n'importe où. Le sujet demande de mesurer la santé des services, de suivre une requête de bout en bout, de journaliser et d'alerter (onglet « Observabilité »).

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Métriques | **Prometheus** · Datadog · InfluxDB | **Prometheus** : standard, gratuit, langage de requête PromQL, règles d'alerte. |
| Tableaux de bord | **Grafana** · Kibana | **Grafana** : se branche sur Prometheus, tableau de bord fourni sous forme de fichier (versionné dans Git). |
| Traces | **OpenTelemetry + Jaeger** · Zipkin | **OpenTelemetry** (standard ouvert, indépendant de l'outil) vers **Jaeger** pour l'affichage. |
| Traitements batch | Lecture directe · **Pushgateway** | **Pushgateway** pour le pipeline du lac, qui s'arrête entre deux passages. |

## Décision
- Chaque service expose `/metrics` : nombre de requêtes et durée par route, santé (`service_healthy`), état des disjoncteurs, commandes par statut, événements Kafka publiés ; plus les métriques de Traefik, de Spark et du lac.
- **Méthode RED** : Rate (débit), Errors (taux d'erreur), Duration (p95).
- Traces : propagation de l'en-tête `traceparent` entre services ; une commande = une trace sur 4 services. Les journaux contiennent le trace_id pour passer d'un log à sa trace.
- Alertes : service injoignable ou dégradé, circuit ouvert, taux d'erreurs serveur > 1 %, p95 > 500 ms, streaming arrêté, lag > 1 000, données temps réel > 60 s, pipeline du lac en retard, qualité < 95 %, entrepôt > 90 %.

- **Mode chaos** (bonus) : un admin peut simuler une panne du service Stock depuis l'onglet Observabilité (`POST /v1/inventory/chaos` : lenteur de 3 s ou erreurs 503, arrêt automatique après 2 minutes au plus). On voit alors le disjoncteur du service Commandes s'ouvrir, les alertes `ServiceDegrade` / `CircuitOuvert` se déclencher, et la métrique `chaos_active` indique que la panne est simulée.

## Conséquences
- ✅ Une panne se voit en moins d'une minute (démo : arrêt du service Stock → DÉGRADÉ, circuit OUVERT, alerte).
- ✅ Configuration (tableaux de bord, alertes) dans Git : reproductible en une commande.
- ⚠️ Les alertes s'affichent dans Prometheus/Grafana mais ne sont envoyées à personne → en production : Alertmanager (email, Slack, astreinte).
- ⚠️ Journaux non centralisés (docker logs) → évolution : Loki ou ELK.
- ⚠️ Traces non échantillonnées (100 %) : coûteux à grande échelle → échantillonnage en production.
