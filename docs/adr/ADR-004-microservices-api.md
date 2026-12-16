# ADR-004 — Microservices, API contract-first et API gateway

**Statut :** accepté — décembre 2026 · **Volet :** 3 (Plateforme & API)

## Contexte
Market doit vendre en continu même si une partie du système tombe : catalogue, stock, paiement et commandes évoluent à des rythmes différents et n'ont pas les mêmes besoins de données. Le sujet impose des API versionnées (/v1), décrites avant d'être codées (contract-first), un point d'entrée unique (gateway), de la résilience (timeouts, retries, circuit breaker) et une transaction répartie sur plusieurs services (Saga), avec idempotence.

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Découpage | Monolithe · **5 microservices** (auth, catalogue, stock, paiement, commandes) + analytics | **Microservices** : une base / un schéma et un compte par service ; un service en panne n'arrête pas les autres. |
| Style d'API | **REST (OpenAPI)** · **GraphQL** · gRPC | **REST** pour les actions (commander, réserver, payer) ; **GraphQL** pour le catalogue (le client choisit les champs, attributs très variables). gRPC écarté : peu lisible pour la démo et l'interface web. |
| Framework | **FastAPI** · Flask · Django | **FastAPI** : OpenAPI/Swagger générés, validation Pydantic, rapide. |
| Gateway | **Traefik** · Kong · Nginx | **Traefik v3** : configuration en fichier, ForwardAuth (vérification du jeton), limitation de débit, métriques Prometheus et traces intégrées. |
| Transaction répartie | 2PC · **Saga orchestrée** · Saga chorégraphiée | **Saga orchestrée** par le service Commandes : réserver le stock → payer → confirmer ; en cas d'échec, compensation (libérer le stock). Plus simple à suivre et à expliquer qu'une chorégraphie. |

## Décision
- Contrats écrits d'abord dans `contracts/` (OpenAPI, GraphQL, JSON Schema des événements), toutes les routes sous **/v1**.
- Gateway Traefik : `/api/v1/...` → bon service ; vérification JWT par ForwardAuth ; **20 requêtes/s (pointe 40)** par client → 429 au-delà.
- Résilience du service Commandes : **timeout 2 s**, **3 essais** avec attente croissante (tenacity), **circuit breaker** (pybreaker : ouvert après 3 échecs, réessai après 10–15 s), **bulkhead** (10 appels simultanés maximum), échec rapide si un circuit est ouvert.
- **Idempotence** : clé d'idempotence par commande, réservation unique par (commande, produit), paiement unique par commande.
- **Scalabilité horizontale** : le service Commandes est sans état ; 2 instances derrière Traefik (répartition à tour de rôle, contrôle de santé `/health`, nouvel essai sur l'autre instance si la connexion échoue) et un **pool de connexions** PostgreSQL. Mesuré avec k6 : débit × 1,75 avec 2 instances, 0,41 % d'erreurs quand une instance est arrêtée en pleine charge (voir [OPTIMISATIONS.md](../OPTIMISATIONS.md)).

## Conséquences
- ✅ Une panne de paiement ne bloque ni le catalogue ni la navigation ; le disjoncteur évite d'empiler les attentes.
- ✅ Les contrats permettent de développer et tester chaque service séparément.
- ⚠️ Plus de pièces à faire tourner (conteneurs, réseau, configuration) qu'un monolithe.
- ⚠️ Cohérence à terme (eventual consistency) entre services : la Saga peut laisser une commande en état intermédiaire si le service Commandes plante en plein milieu → évolution : journal de Saga persistant et reprise automatique.
