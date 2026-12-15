# ADR-006 — Temps réel : Kafka et Spark Structured Streaming

**Statut :** accepté — décembre 2026 · **Volet :** 4 (Temps réel)

## Contexte
Les commandes, mouvements de stock et clics doivent alimenter des chiffres et des alertes en quelques secondes (vue d'ensemble, ruptures, paniers abandonnés), sans ralentir les services qui vendent. Le sujet demande un bus d'événements, du fenêtrage, un watermark, un checkpoint, l'exactly-once et la surveillance du retard (lag).

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Bus d'événements | **Kafka** · RabbitMQ · Redis Streams | **Kafka 3.9 (mode KRaft, sans ZooKeeper)** : messages gardés (relecture possible), partitions pour monter en charge, plusieurs lecteurs indépendants (temps réel ET lac). |
| Traitement | **Spark Structured Streaming** · Flink · Kafka Streams | **Spark 4.0.1** : même outil que le Data Lake ; micro-lots de 5 s suffisent (besoin en secondes). Flink offre une vraie latence événement par événement, inutile ici. |
| Publication | Synchrone (bloquante) · **asynchrone** · pattern Outbox | **Asynchrone, après validation en base** : une panne de Kafka ne bloque pas la vente. Outbox noté comme évolution. |

## Décision
- 4 topics de 3 partitions : `orders` (clé customer_id), `stock` (clé warehouse_id), `deliveries` (clé order_id), `clicks` (clé session_id) → l'ordre est garanti pour une même clé.
- Format commun des messages : event_id, event_type, event_time, source, version (JSON Schema dans contracts/events).
- Spark : fenêtres de **30 s** ; watermark **1 min** (commandes) et **30 s** (clics) ; fenêtre de session de 2 min pour les paniers abandonnés ; checkpoint par requête.
- **Exactly-once** = producteur idempotent (acks=all) + checkpoint Spark + écritures idempotentes (UPSERT, clé unique des alertes). Vérifié : écart de comptage = 0 après arrêt / reprise.
- Surveillance : lag Kafka, débit, durée des micro-lots, événements rejetés par le watermark (Prometheus/Grafana), alertes StreamingArrete et LagKafkaEleve.

## Conséquences
- ✅ Spark peut s'arrêter : les événements attendent dans Kafka, puis sont rattrapés sans perte ni doublon.
- ✅ Le Data Lake lit les mêmes topics sans gêner le temps réel.
- ⚠️ Un événement plus en retard que le watermark n'est pas compté (mesuré dans Grafana).
- ⚠️ Publication après commit sans Outbox : en cas d'arrêt brutal du service entre le commit et l'envoi, un événement peut être perdu.
- ⚠️ Un seul broker Kafka en local → en production : 3 brokers et un facteur de réplication de 3.
