# Optimisations — justification et mesures avant / après

Chaque optimisation répond à un problème identifié, et est **mesurée avant et après** sur la plateforme qui tourne
(mêmes données, même machine). Une seule commande refait toutes les mesures :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1
```

Les sorties brutes sont enregistrées dans `docs/mesures/` (postgres.txt, mongodb.txt, datalake.txt).

**Synthèse** : index PostgreSQL × 4 à × 103 ; index MongoDB : 2 420 documents lus → 1 à 551 ; compaction du lac : 2 072 fichiers → 3 et lecture × 16 ; Copilote : 90 % → 100 % de réponses correctes.

**Méthode commune.** Les mesures ne suppriment rien : l'« avant » est obtenu en interdisant l'optimisation au moteur
(PostgreSQL : `enable_indexscan = off`, `enable_partition_pruning = off` ; MongoDB : `hint({$natural: 1})`, c'est-à-dire
un parcours complet). Chaque requête est répétée 7 fois et on garde la **médiane**, pour lisser les variations du PC.
On mesure aussi le **travail** (blocs lus, documents lus, fichiers ouverts), plus stable que le temps sur un portable.

## 1. PostgreSQL — index ciblés et partitionnement (volet 1)

| # | Problème | Optimisation | Mesure |
|---|---|---|---|
| 1 | « Ventes d'un produit » parcourt toutes les lignes de commande | Index `idx_items_product` | `db/perf/04_optimisations.sql` |
| 2 | Historique d'un client : parcours complet de `orders` | Index `idx_orders_customer` | idem |
| 3 | « Commandes à préparer » (onglet Logistique) : filtre + tri par date | Index composite `idx_orders_status (status, created_at DESC)` : filtre et tri lus directement dans l'index, sans tri | idem |
| 4 | « Produits sous le seuil » (alerte de stock, toutes les 5 s) | Index **partiel** `idx_stock_low` : ne contient QUE les produits concernés, il reste minuscule | idem |
| 5 | Rapports mensuels sur une table qui grossit sans fin | **Partitionnement mensuel** de `orders` : la base n'ouvre que le mois demandé | idem |

**Résultats** (16/12/2026, données de démonstration : 5 000 commandes, 10 001 lignes, 2 420 produits) :

| # | Optimisation | Avant | Après | Gain | Blocs lus | Plan |
|---|---|---|---|---|---|---|
| 1 | Index `idx_items_product` | 3,39 ms | 0,033 ms | **× 103** | 74 → 2 | Seq Scan → Bitmap Index Scan |
| 2 | Index `idx_orders_customer` | 2,40 ms | 0,199 ms | **× 12** | 106 → 19 | Seq Scan → Index / Bitmap Index Scan |
| 3 | Index composite `idx_orders_status` | 4,89 ms | 0,132 ms | **× 37** | 106 → 26 | Seq Scan + tri → Index Scan (plus de tri) |
| 4 | Index partiel `idx_stock_low` | 0,446 ms | 0,109 ms | **× 4** | 16 → 6 | Seq Scan → Index Only Scan |
| 5 | Partitionnement mensuel | 7,23 ms | 7,51 ms | × 1,0 | 106 → 96 | 4 → **1 partition** lue |

**Lecture honnête du n° 5.** L'élagage fonctionne (1 partition lue sur 4), mais sans gain de temps ici : les données de
démonstration sont presque toutes en novembre, donc la partition de novembre contient ~90 % des lignes. Le gain du
partitionnement est proportionnel à la part de l'historique **hors** de la période demandée : avec 2 ans d'historique,
un rapport mensuel lirait 1 partition sur 24. Il sert aussi à l'exploitation : archiver ou supprimer un mois entier
(`DETACH PARTITION`) est instantané, au lieu d'un `DELETE` de millions de lignes.

Charge (pgbench, ADR-001) : ~17 900 transactions/s, latence 0,56 ms, 0 échec.

## 2. MongoDB — index du catalogue (volet 1)

| # | Problème | Optimisation |
|---|---|---|
| 1 | Fiche produit par `product_id` : parcours des 2 420 produits | Index **unique** `uniq_product_id` (garantit aussi l'unicité) |
| 2 | Filtre par catégorie (onglet Catalogue) | Index `idx_category` |
| 3 | Recherche par mots-clés : une expression régulière lit tout le catalogue | Index **texte** `txt_name_description` (mots racinisés, insensible à la casse) |

**Résultats** (catalogue de 2 420 produits) :

| # | Optimisation | Avant | Après | Documents lus | Plan |
|---|---|---|---|---|---|
| 1 | Index unique `uniq_product_id` | 4 ms | < 1 ms | 2 420 → **1** | COLLSCAN → IXSCAN |
| 2 | Index `idx_category` (« Moisturizers ») | 12 ms | 2 ms | 2 420 → **551** (= les résultats) | COLLSCAN → IXSCAN |
| 3 | Index texte (« vitamin c ») | 20 ms | 10 ms | 2 420 → **272** | COLLSCAN → TEXT_MATCH + IXSCAN |

Sans index, chaque requête lit tout le catalogue : le coût grandit avec le nombre de produits. Avec index, il ne
dépend que du nombre de résultats. MongoDB arrondit les temps à la milliseconde : le nombre de documents lus est
l'indicateur fiable à cette taille.

## 3. Data Lake — compaction Delta (« small files problem ») (volet 2)

**Problème.** Le flux Kafka → lac écrit un petit fichier par partition à chaque micro-lot. Lire la table (étape staging)
revient alors à ouvrir des milliers de petits fichiers sur MinIO : le temps passe dans les ouvertures, pas dans la lecture.

**Optimisations.**
1. Micro-lots toutes les **30 s** au lieu de 5 s pour le flux vers le lac (le lac n'a pas besoin de la seconde) : 6 fois moins de fichiers créés.
2. **Compaction** `OPTIMIZE` (Delta Lake) : regroupe les petits fichiers en gros fichiers. Faite automatiquement **toutes les heures par le service lake-stream lui-même**, car sur S3 Delta n'accepte qu'un seul programme écrivain par table (ADR-003). Les anciens fichiers restent dans l'historique (time travel).
3. Partitionnement par `topic` et `_ingest_date` : une lecture des clics d'un jour n'ouvre que ce dossier.

**Mesure** : `python -m lake.compaction` (nombre de fichiers, taille moyenne, temps de lecture des clics ; le nombre de lignes lues est vérifié identique).

**Résultats** (table `raw/kafka/events`, 109 080 événements, après ~1 jour de flux) :

| Indicateur | Avant | Après | Gain |
|---|---|---|---|
| Nombre de fichiers | 2 072 | **3** | ÷ 690 |
| Taille moyenne d'un fichier | 6,9 Ko | 2,9 Mo | — |
| Taille totale | 14,4 Mo | 8,7 Mo | − 40 % (meilleure compression) |
| Première lecture des clics | 114,2 s | **4,7 s** | **× 24** |
| Lecture des clics (médiane) | 69,8 s | **4,4 s** | **× 16** |
| Lignes lues | 109 080 | 109 080 | identiques (aucune perte) |

La compaction elle-même a pris 115 s. Faite toutes les heures, elle ne porte ensuite que sur ~120 nouveaux fichiers.
C'est l'optimisation au plus fort impact du projet : l'étape staging du pipeline lit précisément cette table.

## 4. Copilote IA — qualité mesurée par une évaluation (bonus)

Mesure : `docker exec market-copilot python -m evaluation.run` (20 questions, vrai modèle, données figées).

| Indicateur | v1 | v2 (après correction) |
|---|---|---|
| Questions réussies | 18/20 (90 %) | **20/20 (100 %)** |
| Réponses sans chiffre introuvable | 95 % | 100 % |
| Contenu attendu / interdit | 95 % | 100 % |

**Problème détecté par la v1** : un compte `logistics` sans accès à la santé des services s'entendait répondre
« aucune anomalie » (hallucination) alors que le service Stock était en panne. **Correction** : le modèle reçoit la liste
des outils interdits à ce rôle et la consigne de ne jamais conclure sans vérification. Rapports : `services/copilot/evaluation/RESULTATS-v1.md` et `RESULTATS.md`.

## 5. Fiabilité d'exploitation

| Problème constaté | Correction | Effet |
|---|---|---|
| Après une mise en veille, Spark reste bloqué sans s'arrêter : 908 min sans mise à jour du lac | Garde-fou : un tour du pipeline au-delà de 45 min est arrêté (avec sa JVM) et le suivant démarre | Retard maximal du lac borné à ~55 min au lieu d'infini |
| Spark Streaming planté (hôte `postgres` introuvable) et jamais relancé | `restart: unless-stopped` sur les 25 services permanents | Reprise automatique |
| Kafka déclaré « unhealthy » au démarrage d'un PC chargé | `start_period: 180s` sur son contrôle de santé | Les services qui en dépendent démarrent |
