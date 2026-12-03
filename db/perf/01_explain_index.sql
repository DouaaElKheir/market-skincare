-- Démo EXPLAIN : impact d'un index (volet 1)
-- Requête métier : « toutes les ventes d'un produit »
\timing on

-- 1) AVANT : on supprime l'index pour la démo
DROP INDEX IF EXISTS orders.idx_items_product;
ANALYZE orders.order_items;

\echo '========== AVANT INDEX =========='
EXPLAIN ANALYZE
SELECT order_id, quantity, unit_price_cents
FROM orders.order_items
WHERE product_id = 42;

-- 2) APRÈS : on recrée l'index
CREATE INDEX idx_items_product ON orders.order_items (product_id);
ANALYZE orders.order_items;

\echo '========== APRÈS INDEX =========='
EXPLAIN ANALYZE
SELECT order_id, quantity, unit_price_cents
FROM orders.order_items
WHERE product_id = 42;
