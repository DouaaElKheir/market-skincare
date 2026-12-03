# ADR-002 — MongoDB pour le catalogue produits

**Statut :** Acceptée — 03/12/2026
**Volet :** 1 — Stockage des données (NoSQL)

## Contexte
Le catalogue contient 2 420 produits skincare issus du dataset Sephora. Leurs caractéristiques **varient selon
la catégorie** : un hydratant a une contenance et des ingrédients, un appareil (High Tech Tools) n'a pas
d'ingrédients, un coffret a des variantes. Chaque produit a entre 5 et 12 attributs.
Le catalogue est **surtout lu** (pages produits, recherche), rarement modifié. Il faut une **recherche par
mots-clés** (ex. « vitamin c ») et pouvoir ajouter un nouvel attribut sans modifier toute la base.

## Options étudiées
| Option | Points forts | Points faibles |
|---|---|---|
| PostgreSQL (une colonne par attribut) | Contraintes fortes, jointures | Des dizaines de colonnes presque toujours vides ; chaque nouvel attribut = migration |
| PostgreSQL + colonne JSONB | Un seul moteur, JSON indexable | Mélange deux modèles dans le même service ; le sujet demande un moteur NoSQL |
| **MongoDB** | Document souple (chaque produit a ses propres champs), index texte natif, lecture rapide | Pas de clé étrangère ni de jointure ; validation à faire côté application |
| Cassandra | Très haut débit en écriture | Conçue pour l'écriture massive, pas pour la recherche ni le CRUD d'un catalogue |

## Décision
**MongoDB 7**, base `market`, collection `catalog` : **un document par produit**, avec un champ `attributes`
qui ne contient que les caractéristiques propres au produit.
Selon le théorème **CAP**, la cohérence forte n'est pas critique pour un catalogue : un prix pris en compte
quelques millisecondes plus tard n'a pas de conséquence grave. On privilégie la **souplesse du schéma** et la **lecture rapide**.

Mise en œuvre :
- `product_id` entier unique (1 à 2420) attribué par l'application, `sephora_id` conservé pour la traçabilité
- Prix en centimes (`price_cents`), comme dans PostgreSQL
- `status` active / inactive : un produit déjà commandé est **archivé**, jamais supprimé
- Index : unique sur `product_id`, simple sur `category`, texte sur `name` + `description`
- Import idempotent (upsert) ; collection `counters` pour attribuer les prochains `product_id`

## Conséquences
**Ce que ça apporte**
- Chaque produit porte seulement ses propres attributs : pas de colonnes vides
- Recherche par mots-clés native (index texte)
- Ajout d'un attribut sans migration

**Ce que ça coûte / risques**
- Pas de clé étrangère avec PostgreSQL : le lien `product_id` est vérifié par le code (API Catalogue)
- Pas de jointure : pour afficher le nom d'un produit dans une commande, le service Commandes appelle l'API Catalogue
- Validation des champs côté application

**Plan B / évolution**
Ajouter un **JSON Schema validator** MongoDB pour imposer les champs obligatoires (name, price_cents, status).
En production : un **replica set** (3 nœuds) pour la haute disponibilité, puis du sharding si le catalogue grossit fortement.
