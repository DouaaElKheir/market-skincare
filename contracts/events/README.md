# Contrats des événements Kafka (v1)

Écrits AVANT le code (contract-first). Tous les événements sont en JSON et partagent une **enveloppe commune** :

| Champ | Type | Sens |
|---|---|---|
| `event_id` | UUID (texte) | Identifiant unique de l'événement : sert à éliminer les doublons (exactly-once) |
| `event_type` | texte | `order_completed`, `stock_changed`, `delivery_updated`, `click` |
| `event_time` | date ISO 8601 UTC | Moment où l'événement s'est produit (utilisé par les fenêtres de temps de Spark) |
| `source` | texte | Service ou programme qui a émis l'événement |
| `version` | entier | Version du format (1) |

| Topic | Clé (= partition) | Émis par | Schéma |
|---|---|---|---|
| `orders` | `customer_id` | service Commandes, à la fin de la Saga | `order_completed.schema.json` |
| `stock` | `warehouse_id` | service Stock, à chaque mouvement | `stock_changed.schema.json` |
| `deliveries` | `order_id` | service Commandes, à chaque étape de livraison (préparation, livraison) | `delivery_updated.schema.json` |
| `clicks` | `session_id` | simulateur de navigation | `click.schema.json` |

La **clé** décide de la partition : tous les messages d'un même entrepôt vont dans la même partition,
donc ils restent dans l'ordre (le sujet recommande de « partitionner Kafka par warehouse_id »).
Prix en centimes. Dates en UTC.
