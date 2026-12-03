# ADR-001 — PostgreSQL pour les commandes, le stock, les paiements et l'authentification

**Statut :** Acceptée — 03/12/2026
**Volet :** 1 — Stockage des données (SQL)

## Contexte
Market Skincare doit enregistrer des commandes, réserver du stock et encaisser des paiements.
Ces données doivent être **toujours exactes** : on ne doit jamais vendre un produit qui n'est plus en stock,
ni enregistrer une commande à moitié. Volume visé : plusieurs millions d'événements par jour, avec des pics
(soldes, Black Friday). Chaque microservice doit être propriétaire de ses données.

## Options étudiées
| Option | Points forts | Points faibles |
|---|---|---|
| **PostgreSQL** | Transactions ACID, clés étrangères, contraintes CHECK, partitionnement natif, schémas et rôles par service, open source | Montée en charge en écriture surtout verticale (un serveur plus puissant) |
| MongoDB | Schéma souple, montée en charge horizontale | Transactions multi-documents plus lourdes, pas de clé étrangère |
| Cassandra | Très haut débit en écriture, toujours disponible | Cohérence éventuelle : les données sont exactes « avec un peu de retard », pas de jointure ni de transaction |

## Décision
**PostgreSQL 16**, un seul serveur avec **un schéma et un rôle SQL par service** (orders, inventory, payments, auth).
Selon le théorème **CAP**, on privilégie la **cohérence** (C) : pour une commande ou un stock, une donnée fausse
coûte plus cher qu'une indisponibilité de quelques secondes. PostgreSQL garantit l'**ACID** : une commande
s'enregistre en entier ou pas du tout.

Mise en œuvre :
- Contraintes : clés étrangères, CHECK sur quantités et montants, prix en centimes (entiers)
- Partitionnement de `orders` par mois ; index ciblés (dont un index partiel pour les ruptures de stock)
- Idempotence : `idempotency_key` unique, un seul paiement par commande
- Isolation : un service ne lit jamais les tables d'un autre ; les liens entre services passent par les API

## Conséquences
**Ce que ça apporte**
- Intégrité garantie par la base. Test de charge pgbench : ~17 900 transactions/s, latence 0,56 ms, 0 échec, intégrité vérifiée ensuite
- Index : requête 8 fois plus rapide (coût 199 → 17, vérifié par EXPLAIN ANALYZE)
- Sauvegarde automatisée (pg_dump + rotation sur 7 fichiers) et restauration testée (5 000 → 0 → 5 000 lignes)

**Ce que ça coûte / risques**
- Pas de clé étrangère entre services : `product_id` et `order_id` doivent être vérifiés par le code
- Une commande touche 3 services : la cohérence entre eux passe par le **pattern Saga**
- Un serveur unique est un point de défaillance

**Plan B / évolution**
D'abord un serveur plus puissant (scale-up), puis des **réplicas en lecture** pour les tableaux de bord.
En production : un service managé (AWS RDS, Azure Database for PostgreSQL) avec réplication et restauration à la seconde (PITR).
