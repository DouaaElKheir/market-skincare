# Market Skincare — plateforme data e-commerce

[![CI](https://github.com/DouaaElKheir/market-skincare/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/DouaaElKheir/market-skincare/actions/workflows/ci.yml)

Projet final du MS **Data & Generative AI Engineering** (EFREI) — module Data Use Case.
**Market** est une boutique en ligne de soins de la peau construite sur les données réelles du jeu Kaggle
[Sephora Products and Skincare Reviews](https://www.kaggle.com/datasets/nadyinky/sephora-products-and-skincare-reviews) :
2 420 produits skincare, 500 clients, 5 000 commandes historiques, ~50 000 avis clients.

Équipe : Douaa EL KHEIR · Malak EL BAKALI

---

## Les 4 volets

| Volet | Ce qui est construit | Technologies |
|---|---|---|
| **1. SQL / NoSQL** | Commandes, stock, paiements en relationnel (un schéma et un compte par service, partitions mensuelles, index, sauvegardes) ; catalogue en documents (attributs variables, recherche plein texte) | PostgreSQL 16, MongoDB 7 |
| **2. Data Lake & Lakehouse** | Lac en 4 zones (raw → staging → curated → consumption) + quarantaine ; ingestion batch et streaming ; contrôles qualité ; pseudonymisation des emails ; catalogue des données ; time travel | MinIO (S3), Delta Lake 4.0, Spark 4.0 |
| **3. Plateforme & API** | 5 microservices + analytics, API contract-first `/v1` (REST + GraphQL), gateway, JWT + rôles (401/403), limitation de débit, résilience (timeout, retry, circuit breaker, bulkhead), Saga avec compensation, idempotence, observabilité | FastAPI, Strawberry, Traefik, Prometheus, Grafana, OpenTelemetry, Jaeger |
| **4. Temps réel** | Événements commandes / stock / clics ; KPI par fenêtres de 30 s, watermark, paniers abandonnés, alertes de rupture ; exactly-once vérifié après panne ; lag surveillé | Kafka 3.9 (KRaft), Spark Structured Streaming |

## Architecture

```mermaid
flowchart LR
  UI[Interface web<br/>localhost:8080] --> GW[Gateway Traefik<br/>JWT · 429]
  GW --> AUTH[auth] & CAT[catalog<br/>GraphQL] & INV[inventory] & PAY[payments] & ORD[orders<br/>Saga] & ANA[analytics]
  ORD -->|réserver / payer / compenser| INV & PAY
  ORD -->|produits| CAT
  CAT --> MG[(MongoDB)]
  AUTH & INV & PAY & ORD --> PG[(PostgreSQL)]
  ORD & INV -->|événements| K{{Kafka}}
  SIM[Simulateur de clics] --> K
  K --> SS[Spark Streaming<br/>fenêtres · watermark] --> PGA[(PostgreSQL analytics)] --> ANA
  K --> LS[Spark → lac raw]
  PG & MG --> LP[Pipeline du lac<br/>toutes les 10 min]
  LS & LP --> LAKE[(MinIO + Delta<br/>raw · staging · curated · consumption)]
  PROM[Prometheus] -.-> GRAF[Grafana]
```

## Démarrage

**Prérequis :** Docker Desktop avec **au moins 6 Go de mémoire** (Réglages → Resources → Memory), Git.

```bash
# 1. Récupérer le projet
git clone https://github.com/DouaaElKheir/market-skincare.git
cd market-skincare

# 2. Les secrets : copier le modèle, puis remplacer chaque « changeme »
cp .env.example .env

# 3. Les données Kaggle (non versionnées) : télécharger le jeu Sephora, puis copier 2 fichiers
mkdir -p data/kaggle
cp <dossier_kaggle>/product_info.csv <dossier_kaggle>/reviews_1250-end.csv data/kaggle/

# 4. Tout démarrer, en une commande
docker compose up -d --build
```

Au premier démarrage, tout se prépare automatiquement : schémas, comptes et données de PostgreSQL ;
import du catalogue dans MongoDB (`catalog-init`) ; topics Kafka (`kafka-init`) ; bucket, zones et comptes du lac (`lake-init`).
La première construction prend 5 à 10 minutes (images Spark).

Sur une machine de 8 Go, on peut ne démarrer que ce qu'une démo utilise :
```bash
bash scripts/demarrer.sh base            # bases + microservices + gateway
bash scripts/demarrer.sh base temps-reel # + Kafka, simulateur, Spark Streaming
bash scripts/demarrer.sh base lac obs    # + Data Lake, Prometheus, Grafana
docker compose stop                      # tout arrêter sans rien effacer
```

## Les adresses

| Outil | Adresse | Identifiants |
|---|---|---|
| **Interface Market** (5 onglets + Accès & rôles) | **http://localhost:8080** | comptes de démo ci-dessous |
| **API (gateway)** | http://localhost:8080/api/v1/... | jeton JWT (voir ci-dessous) |
| Tableau de bord Traefik | http://localhost:8090 | — |
| Swagger de chaque service | http://localhost:8005/docs (auth), 8002 (stock), 8003 (paiement), 8004 (commandes), 8006 (analytics), 8007 (copilote) | — |
| GraphiQL (catalogue) | http://localhost:8001/v1/graphql | — |
| **Grafana** | http://localhost:3000 | admin / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | — |
| Jaeger (traces) | http://localhost:16686 | — |
| Kafka UI | http://localhost:8085 | — |
| Spark UI (temps réel / lac) | http://localhost:4040 · http://localhost:4041 | — |
| **Console MinIO (lac)** | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| pgAdmin | http://localhost:5050 | `PGADMIN_DEFAULT_EMAIL` / `PGADMIN_DEFAULT_PASSWORD` |
| Mongo Express | http://localhost:8081 | — |

**Comptes de démonstration** (mot de passe = `DEMO_PASSWORD` du `.env`) :

| Email | Rôle |
|---|---|
| admin@market.test | admin |
| catalog@market.test | catalog_manager |
| analyst@market.test | analyst |
| logistics@market.test | logistics |

```bash
TOKEN=$(curl -s -X POST http://localhost:8080/api/v1/auth/login -H "Content-Type: application/json" \
  -d '{"email":"admin@market.test","password":"<DEMO_PASSWORD>"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
curl -s http://localhost:8080/api/v1/warehouses -H "Authorization: Bearer $TOKEN"
```

## Les démos

| Script | Ce qu'il montre |
|---|---|
| `bash scripts/demo_securite.sh` | 401 sans jeton / jeton invalide, 403 mauvais rôle, 200, 201, puis 429 en rafale |
| `bash scripts/demo_saga.sh` | Commande payée ; paiement refusé → stock rendu (compensation) ; service Stock arrêté → circuit ouvert |
| `bash scripts/generer_trafic.sh` | Du trafic pour remplir Grafana |
| `bash scripts/demo_temps_reel.sh` | Spark arrêté pendant que des commandes arrivent, reprise depuis le checkpoint, **écart = 0** (exactly-once) |
| `bash scripts/demo_lake.sh` | Lac partie A : droits par zone, ingestion batch ×2, **time travel** Delta |
| `bash scripts/demo_lake_B.sh` | Lac partie B : qualité + quarantaine, pseudonymisation, indicateurs, catalogue des données |
| Onglet **Observabilité → Mode chaos** (admin) | Panne simulée du service Stock (lenteur ou 503, 2 min) : disjoncteur ouvert, alertes, diagnostic par le Copilote |
| Onglet **Copilote** | Assistant IA en lecture seule ; « que dois-je réapprovisionner ? » → propositions à **Confirmer** d'un clic |
| `powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1` | Optimisations avant / après : index PostgreSQL et MongoDB, compaction Delta → `docs/mesures/` |
| `powershell -ExecutionPolicy Bypass -File scripts\test_charge.ps1` | Test de charge k6 : 1 vs 2 instances du service Commandes, panne d'une instance en pleine charge |
| `docker exec market-copilot python -m evaluation.run` | Évaluation du Copilote (20 questions, vrai modèle, données figées) → `docker cp market-copilot:/app/evaluation/RESULTATS.md services/copilot/evaluation/` |

## Organisation du dépôt

```
contracts/      contrats écrits AVANT le code : OpenAPI (REST), GraphQL, JSON Schema des événements
services/       auth, catalog, inventory, payments, orders (Saga), analytics, copilot (IA) — FastAPI, un dossier par service
gateway/        configuration Traefik (routes, ForwardAuth JWT, limitation de débit)
db/             scripts PostgreSQL (rôles, schéma, seed, analytics, lac), import MongoDB, tests de performance
simulator/      générateur d'événements (clics, paniers abandonnés, événements en retard)
streaming/      job Spark Structured Streaming (KPI, alertes, exactly-once)
lakehouse/      Data Lake : ingestion, staging, curated, consumption, catalogue, time travel
monitoring/     Prometheus (cibles, alertes) et Grafana (tableau de bord fourni)
docs/adr/       les décisions d'architecture (ADR-001 à ADR-009) et les optimisations mesurées (OPTIMISATIONS.md, mesures/)
scripts/        démos, démarrage partiel, initialisation de la base du CI
.github/        pipeline CI (GitHub Actions)
```

## Décisions d'architecture

| ADR | Sujet |
|---|---|
| [ADR-001](docs/adr/ADR-001-postgresql.md) | PostgreSQL pour les transactions |
| [ADR-002](docs/adr/ADR-002-mongodb.md) | MongoDB pour le catalogue |
| [ADR-003](docs/adr/ADR-003-data-lake.md) | Data Lake : MinIO + Delta Lake + Spark, 4 zones |
| [ADR-004](docs/adr/ADR-004-microservices-api.md) | Microservices, API contract-first, gateway, résilience, Saga |
| [ADR-005](docs/adr/ADR-005-securite.md) | Authentification, rôles et sécurité |
| [ADR-006](docs/adr/ADR-006-temps-reel.md) | Kafka et Spark Structured Streaming |
| [ADR-007](docs/adr/ADR-007-observabilite.md) | Métriques, traces, journaux et alertes |
| [ADR-008](docs/adr/ADR-008-copilote-ia.md) | Bonus : Copilote IA (Gemini, outils en lecture seule, mode de secours) |
| [ADR-009](docs/adr/ADR-009-haute-disponibilite.md) | Haute disponibilité : résilience mesurée en local, cible de production par composant |
| [OPTIMISATIONS](docs/OPTIMISATIONS.md) | Optimisations justifiées, mesurées avant / après (PostgreSQL, MongoDB, Data Lake, Copilote) |

## Tests et CI

À chaque push, GitHub Actions ([ci.yml](.github/workflows/ci.yml)) vérifie qu'aucun secret n'est versionné (gitleaks)
et que `docker-compose.yml` est valide, puis lance tous les tests en parallèle : les 6 services sur une base PostgreSQL
neuve créée avec nos scripts SQL, le simulateur, le job temps réel et le pipeline du lac (Spark).

Lancer les tests d'un service en local (base démarrée) :
```bash
cd services/inventory
DATABASE_URL=postgresql://inventory_svc:<mot_de_passe>@localhost:5432/market python -m pytest -q
```

## Sécurité

- Aucun secret dans le dépôt : tout est dans `.env` (ignoré par Git), `.env.example` sert de modèle.
- Un compte de base par service avec uniquement ses tables ; comptes en lecture seule pour le lac.
- Jeton JWT de 15 min, rôles vérifiés à la gateway **et** dans chaque service.
- Lac : le compte consommateur ne lit que `consumption/` ; emails pseudonymisés dès `staging`.
