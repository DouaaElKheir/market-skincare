# ADR-009 — Haute disponibilité : ce qui tourne en local, et le passage en production

**Statut :** accepté — décembre 2026 · **Volet :** 3 (Plateforme) · transversal

## Contexte
La plateforme tourne sur **un seul PC** (Docker Compose, 28 conteneurs). Les composants qui gardent des données
(PostgreSQL, MongoDB, Kafka, MinIO) n'ont qu'**un nœud** chacun : ce sont des points de défaillance uniques.
Le sujet demande une architecture « qui tient la charge et résiste aux pannes ».

## Options étudiées
| Option | Pour | Contre |
|---|---|---|
| Clusters locaux (3 brokers Kafka, replica set MongoDB, réplica PostgreSQL) dans Docker | Montre la configuration | **Ne protège de rien** : tous les nœuds tombent avec le PC. + 2 à 3 Go de mémoire sur une machine déjà chargée, risque de déstabiliser le streaming et la Saga |
| **Haute disponibilité là où elle se démontre en local, et cible de production documentée** | Mesurable aujourd'hui ; honnête sur les limites | Les clusters de données ne sont pas démontrés |

## Décision
**1. En local, on démontre la résilience applicative (mesurée) :**

| Mécanisme | Où | Preuve |
|---|---|---|
| Services sans état répliqués derrière un répartiteur | 2 instances de Commandes derrière Traefik (contrôle de santé, nouvel essai) | k6 : débit × 1,75 ; une instance arrêtée en pleine charge → 0,41 % d'erreurs (`docs/mesures/charge.txt`) |
| Isolation des pannes | timeout, retry, circuit breaker, bulkhead (ADR-004) | mode chaos : panne du Stock → disjoncteur ouvert, le catalogue et la navigation continuent |
| Cohérence malgré les pannes | Saga avec compensation, idempotence | `scripts/demo_saga.sh` |
| Aucune perte d'événement | Kafka garde 7 jours ; checkpoints Spark ; puits idempotents | arrêt de Spark pendant des commandes → écart = 0 (`scripts/demo_temps_reel.sh`) |
| Reprise après plantage | `restart: unless-stopped` (25 services), garde-fou du pipeline du lac (45 min) | redémarrage automatique constaté le 16/12 |
| Sauvegarde | `pg_dump` automatique, rotation sur 7 fichiers | restauration testée : 5 000 → 0 → 5 000 lignes (ADR-001) |
| Détection | Prometheus, alertes, Grafana, Jaeger (ADR-007) | une panne se voit en moins d'une minute |

**2. En production, chaque point de défaillance unique a sa cible :**

| Composant | Aujourd'hui | Cible de production | Ce que ça apporte |
|---|---|---|---|
| Services API | Commandes × 2, les autres × 1 | Kubernetes : ≥ 3 réplicas par service sur plusieurs zones, autoscaling (HPA) sur le CPU, sondes `/health` | Perte d'une machine ou d'une zone sans coupure |
| Gateway | 1 Traefik | 2+ Traefik derrière un répartiteur cloud (ou Ingress Kubernetes) | Plus de porte d'entrée unique |
| PostgreSQL | 1 nœud | Service managé **multi-zone** (RDS / Azure Database) : réplica synchrone et bascule automatique, réplicas en lecture pour les tableaux de bord, restauration à la seconde (PITR) | RPO ≈ 0, RTO ≈ 1-2 min |
| MongoDB | 1 nœud | **Replica set** de 3 nœuds (Atlas), écritures `w: majority` | Bascule automatique en quelques secondes |
| Kafka | 1 broker, réplication 1 | **3 brokers**, `replication.factor = 3`, `min.insync.replicas = 2`, producteurs `acks=all` (déjà le cas) | Perte d'un broker sans perte de message |
| Spark | `local[2]` dans un conteneur | Cluster (Kubernetes ou Databricks), checkpoints sur S3 (déjà le cas pour le lac) | Reprise sur un autre nœud |
| Lac (MinIO) | 1 nœud | S3 (durabilité 99,999999999 %) ou MinIO distribué avec codes d'effacement ; LogStore DynamoDB pour plusieurs écrivains Delta | Données du lac non perdues |
| Secrets | `.env` | Gestionnaire de secrets (Vault, AWS Secrets Manager), rotation | — |

**Objectifs proposés** (à valider avec le métier) : disponibilité 99,9 % pour la prise de commande ;
RPO ≤ 1 min et RTO ≤ 15 min pour les données transactionnelles ; le lac et les tableaux de bord peuvent avoir quelques minutes de retard.

## Conséquences
- ✅ La résilience est **mesurée**, pas seulement décrite ; les points de défaillance uniques sont listés avec leur remède.
- ✅ Le passage à la production ne change pas le code : mêmes images, mêmes contrats, mêmes variables d'environnement.
- ⚠️ En local, une panne du PC ou de PostgreSQL arrête tout : c'est assumé pour un environnement de démonstration.
- ⚠️ Le coût de la cible (instances multi-zones, 3 brokers) est à mettre en regard du chiffre d'affaires protégé.
