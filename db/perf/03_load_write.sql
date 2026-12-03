-- Écriture : création d'une commande complète (transaction ACID)
\set cid random(1, 500)
\set pid random(1, 2420)
\set qty random(1, 2)
\set price random(1500, 5000)
BEGIN;
WITH o AS (
  INSERT INTO orders.orders (customer_id, status, total_cents, idempotency_key)
  VALUES (:cid, 'PENDING', :qty * :price, gen_random_uuid())
  RETURNING id, created_at
)
INSERT INTO orders.order_items (order_id, order_created_at, product_id, quantity, unit_price_cents)
SELECT id, created_at, :pid, :qty, :price FROM o;
COMMIT;
