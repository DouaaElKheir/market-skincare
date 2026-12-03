-- Données de test (seed) — Market Skincare
-- product_id 1..2420 = les 2 420 produits Skincare chargés par Malak dans MongoDB

-- Entrepôts
INSERT INTO inventory.warehouses (name, capacity_units) VALUES
  ('Entrepôt Paris Nord', 60000),
  ('Entrepôt Lyon Sud',   50000),
  ('Entrepôt Lille',      40000),
  ('Entrepôt Marseille',  45000);

-- Stock : 1 ligne par produit, réparti sur les 4 entrepôts
INSERT INTO inventory.stock (product_id, warehouse_id, quantity, reorder_level)
SELECT p, (p % 4) + 1, (random() * 80)::int, 10
FROM generate_series(1, 2420) AS p;

-- 500 clients fictifs
INSERT INTO orders.customers (name, email, skin_type, city)
SELECT 'Client ' || i,
       'client' || i || '@example.com',
       (ARRAY['normal','dry','oily','combination'])[1 + (i % 4)],
       (ARRAY['Paris','Lyon','Lille','Marseille','Bordeaux','Nantes'])[1 + (i % 6)]
FROM generate_series(1, 500) AS i;

-- 5 000 commandes sur nov.–déc. 2026
INSERT INTO orders.orders (customer_id, status, total_cents, idempotency_key, created_at)
SELECT 1 + (random() * 499)::int,
       (ARRAY['PAID','PAID','PAID','PREPARING','DELIVERED','PAYMENT_FAILED'])[1 + floor(random() * 6)::int],
       0,
       gen_random_uuid(),
       timestamptz '2026-11-01' + random() * interval '33 days'
FROM generate_series(1, 5000);

-- 1 à 3 lignes par commande
INSERT INTO orders.order_items (order_id, order_created_at, product_id, quantity, unit_price_cents)
SELECT o.id, o.created_at,
       1 + (random() * 2419)::int,
       1 + (random())::int,
       (1500 + random() * 3500)::int
FROM orders.orders o
CROSS JOIN LATERAL generate_series(1, 1 + (o.id % 3)) AS g;

-- Total de chaque commande = somme de ses lignes
UPDATE orders.orders o
SET total_cents = t.total
FROM (SELECT order_id, order_created_at, SUM(quantity * unit_price_cents) AS total
      FROM orders.order_items GROUP BY 1, 2) t
WHERE o.id = t.order_id AND o.created_at = t.order_created_at;

-- Paiements (règle du sujet : refus au-dessus de 200 €)
INSERT INTO payments.payments (order_id, amount_cents, status, created_at)
SELECT id, total_cents,
       CASE WHEN status = 'PAYMENT_FAILED' OR total_cents > 20000 THEN 'REFUSED' ELSE 'ACCEPTED' END,
       created_at
FROM orders.orders WHERE total_cents > 0;

-- Cohérence : paiement refusé => commande PAYMENT_FAILED
UPDATE orders.orders o SET status = 'PAYMENT_FAILED'
FROM payments.payments p WHERE p.order_id = o.id AND p.status = 'REFUSED';

ANALYZE;
