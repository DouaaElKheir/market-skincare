-- Lecture : un analyste consulte les commandes d'un client au hasard
\set cid random(1, 500)
SELECT id, status, total_cents, created_at
FROM orders.orders
WHERE customer_id = :cid
ORDER BY created_at DESC
LIMIT 20;
