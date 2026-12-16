# Optimisations — justification et mesures avant / après

Chaque optimisation répond à un problème identifié, et est **mesurée avant et après** sur la plateforme qui tourne
(mêmes données, même machine). Une seule commande refait toutes les mesures :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1
```

Les sorties brutes sont enregistrées dans `docs/mesures/` (postgres.txt, mongodb.txt, datalake.txt).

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

**Résultats** : _à compléter avec docs/mesures/postgres.txt_

Charge (pgbench, ADR-001) : ~17 900 transactions/s, latence 0,56 ms, 0 échec.

## 2. MongoDB — index du catalogue (volet 1)

| # | Problème | Optimisation |
|---|---|---|
| 1 | Fiche produit par `product_id` : parcours des 2 420 produits | Index **unique** `uniq_product_id` (garantit aussi l'unicité) |
| 2 | Filtre par catégorie (onglet Catalogue) | Index `idx_category` |
| 3 | Recherche par mots-clés : une expression régulière lit tout le catalogue | Index **texte** `txt_name_description` (mots racinisés, insensible à la casse) |

**Résultats** : _à compléter avec docs/mesures/mongodb.txt_

## 3. Data Lake — compaction Delta (« small files problem ») (volet 2)

**Problème.** Le flux Kafka → lac écrit un petit fichier par partition à chaque micro-lot. Lire la table (étape staging)
revient alors à ouvrir des milliers de petits fichiers sur MinIO : le temps passe dans les ouvertures, pas dans la lecture.

**Optimisations.**
1. Micro-lots toutes les **30 s** au lieu de 5 s pour le flux vers le lac (le lac n'a pas besoin de la seconde) : 6 fois moins de fichiers créés.
2. **Compaction** `OPTIMIZE` (Delta Lake) : regroupe les petits fichiers en gros fichiers. Faite automatiquement **toutes les heures par le service lake-stream lui-même**, car sur S3 Delta n'accepte qu'un seul programme écrivain par table (ADR-003). Les anciens fichiers restent dans l'historique (time travel).
3. Partitionnement par `topic` et `_ingest_date` : une lecture des clics d'un jour n'ouvre que ce dossier.

**Mesure** : `python -m lake.compaction` (nombre de fichiers, taille moyenne, temps de lecture des clics ; le nombre de lignes lues est vérifié identique).

**Résultats** : _à compléter avec docs/mesures/datalake.txt_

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
