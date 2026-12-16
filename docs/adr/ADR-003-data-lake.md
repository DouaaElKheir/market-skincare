# ADR-003 — Data Lake : MinIO + Delta Lake + Spark, en 4 zones

**Statut :** accepté — décembre 2026 · **Volet :** 2 (Data Lake & Lakehouse)

## Contexte
Market doit croiser des données de sources différentes : commandes, stock et paiements (PostgreSQL), catalogue (MongoDB), événements temps réel (Kafka) et avis clients (fichiers CSV Kaggle). Ces données doivent alimenter des analyses (ventes, remplissage des entrepôts) sans charger les bases des microservices.
Le sujet impose un stockage objet (MinIO ou S3, pas un dossier local), 4 zones raw → staging → curated → consumption, un format de table avec time travel, des transformations Spark en batch ET en streaming, des contrôles qualité avec quarantaine, un catalogue, et la pseudonymisation des emails dès staging.

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Stockage objet | MinIO (image Chainguard) · RustFS · vrai S3 (AWS) | **MinIO (Chainguard)** : API S3 identique à AWS, gratuit, local. L'image officielle n'est plus publiée depuis octobre 2025 ; Chainguard la reconstruit et la maintient. |
| Format de table | Parquet seul · **Delta Lake** · Apache Iceberg | **Delta Lake 4.0.1** : transactions ACID, historique des versions (time travel), MERGE, puits streaming exactly-once ; s'intègre en 2 lignes à Spark 4.0. Iceberg est plus neutre (multi-moteurs) mais plus lourd à configurer (catalogue obligatoire). |
| Moteur | **Spark 4.0.1** · Pandas · Flink | **Spark** : déjà utilisé au volet 4 (même langage, même image de base), batch et streaming avec la même API. |
| Format en raw | colonnes typées · **JSON brut** | **JSON brut** (colonne `payload`) : la donnée est gardée telle que reçue ; un changement de schéma de la source ne casse pas l'ingestion. Le typage se fait en staging. |

## Décision
- Un bucket `market-lake`, 5 dossiers : `raw/`, `staging/`, `curated/`, `consumption/` et `quarantine/` (lignes rejetées).
- Ingestion **batch** (PostgreSQL via un compte SQL en lecture seule, MongoDB, CSV) : une photo par jour, remplacée si on relance le même jour (`replaceWhere`) → idempotent.
- Ingestion **streaming** : Kafka → `raw/kafka/events` en continu, checkpoint dans le lac ; le puits Delta enregistre l'identifiant de chaque micro-lot → **exactly-once**.
- **Sécurité** : 3 comptes MinIO. Administrateur (initialisation seulement) ; `lake-pipeline` (lecture/écriture du bucket du lac uniquement) ; `lake-consumer` (lecture de `consumption/` uniquement). Le schéma `auth` (mots de passe hachés) n'est jamais copié dans le lac.

- **Staging** : typage par schéma explicite, dédoublonnage, contrôles qualité déclaratifs (une règle = une condition) ; les lignes rejetées vont en **quarantaine** avec la liste des règles échouées. Emails et auteurs d'avis **pseudonymisés** (SHA-256 avec clé secrète), nom supprimé.
- **Curated** : tables métier reliées (dim_product, dim_customer, fact_order_lines) ; contrôle de cohérence entre sources (produit absent du catalogue → quarantaine) ; stock actuel = photo de la base + événements Kafka plus récents.
- **Consumption** : indicateurs (ventes par jour et catégorie, par type de peau, top produits, remplissage des entrepôts avec alerte > 90 %, historique horaire par MERGE).
- **Catalogue** : régénéré à chaque passage (JSON + Markdown dans consumption/catalogue) : description, source, propriétaire, données personnelles, colonnes, lignes, version, qualité.
- **Orchestration** : service lake-pipeline, un passage toutes les 10 min ; métriques envoyées au Pushgateway de Prometheus ; alertes LacPipelineEnRetard, QualiteDegradee, EntrepotPresquePlein.

## Conséquences
- ✅ Les analyses ne touchent plus les bases de production ; chaque table garde son historique (time travel, `RESTORE`).
- ✅ Relancer un traitement ne crée pas de doublon (photo du jour remplacée, puits streaming idempotent).
- ⚠️ La zone raw contient des données personnelles en clair : accès réservé au compte pipeline, pseudonymisation dès staging.
- ⚠️ Delta sur S3 : un seul programme doit écrire dans une table donnée à la fois (sinon il faut un « LogStore » avec verrou, ex. DynamoDB). C'est le cas ici : chaque table a un seul écrivain.
- ⚠️ Photo complète chaque jour : simple, mais ne passerait pas à des millions de lignes → évolution : lecture incrémentale ou CDC (Debezium).
- ⚠️ Le streaming écrit un petit fichier par micro-lot : déclenchement toutes les 30 s (et non 5 s), et compaction `OPTIMIZE` **toutes les heures par le service lake-stream lui-même** (seul écrivain de la table). Gain mesuré : voir [OPTIMISATIONS.md](../OPTIMISATIONS.md).
- ⚠️ Après une mise en veille, Spark peut rester bloqué : un garde-fou arrête un tour du pipeline au-delà de 45 min (`LAKE_PIPELINE_TIMEOUT`).
- ⚠️ Pseudonymiser n'est pas anonymiser : avec la clé (LAKE_PSEUDO_KEY), on peut refaire le calcul. La clé est un secret (.env) ; la changer rend les anciens codes inutilisables pour relier les clients.
- ⚠️ La boucle « toutes les 10 min » est simple mais limitée (pas de reprise par étape, pas de dépendances entre traitements) → évolution : un orchestrateur (Airflow, Dagster).
