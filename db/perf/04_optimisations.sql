-- =====================================================================
-- Mesures AVANT / APRÈS des optimisations PostgreSQL (non destructif : on ne supprime aucun index).
--   « avant » = le même SQL quand le planificateur n'a pas le droit d'utiliser les index
--               (enable_indexscan / bitmapscan / indexonlyscan = off) ou l'élagage de partitions
--   « après » = le fonctionnement normal.
-- Chaque requête est exécutée 7 fois ; on garde la médiane du temps d'exécution (EXPLAIN ANALYZE).
-- Lancer : powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1   (fait aussi MongoDB et le lac)
-- =====================================================================
\pset footer off
SET client_min_messages = warning;

CREATE OR REPLACE FUNCTION pg_temp.mesure(q text, n int DEFAULT 7)
RETURNS TABLE(ms numeric, blocs bigint, noeuds text, partitions int) LANGUAGE plpgsql AS $$
DECLARE j json; t numeric[] := '{}';
BEGIN
  FOR i IN 1..n LOOP
    EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || q INTO j;
    t := t || (j->0->>'Execution Time')::numeric;
  END LOOP;
  ms := (SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY x)::numeric, 3) FROM unnest(t) x);
  blocs := COALESCE((j->0->'Plan'->>'Shared Hit Blocks')::bigint, 0) + COALESCE((j->0->'Plan'->>'Shared Read Blocks')::bigint, 0);
  noeuds := (SELECT string_agg(DISTINCT m[1], ' + ') FROM regexp_matches(j::text, '"Node Type": "([^"]+)"', 'g') m
             WHERE m[1] NOT IN ('Limit', 'Aggregate', 'Sort', 'Result', 'Append', 'Merge Append', 'Gather'));
  partitions := (SELECT count(DISTINCT m[1]) FROM regexp_matches(j::text, '"Relation Name": "(orders_\d{4}_\d{2}|orders_default)"', 'g') m);
  RETURN NEXT;
END $$;

CREATE TEMP TABLE resultats(num int, optimisation text, requete text, avant_ms numeric, apres_ms numeric,
                            avant_blocs bigint, apres_blocs bigint, plan_avant text, plan_apres text,
                            part_avant int, part_apres int);

CREATE OR REPLACE FUNCTION pg_temp.comparer(num int, opt text, q text, sans text[]) RETURNS void LANGUAGE plpgsql AS $$
DECLARE a record; b record; s text;
BEGIN
  FOREACH s IN ARRAY sans LOOP EXECUTE format('SET %s = off', s); END LOOP;
  SELECT * INTO a FROM pg_temp.mesure(q);
  FOREACH s IN ARRAY sans LOOP EXECUTE format('RESET %s', s); END LOOP;
  SELECT * INTO b FROM pg_temp.mesure(q);
  INSERT INTO resultats VALUES (num, opt, q, a.ms, b.ms, a.blocs, b.blocs, a.noeuds, b.noeuds, a.partitions, b.partitions);
END $$;

ANALYZE orders.orders; ANALYZE orders.order_items; ANALYZE inventory.stock;
\o /dev/null

SELECT pg_temp.comparer(1, 'Index idx_items_product (ventes d''un produit)',
  'SELECT order_id, quantity, unit_price_cents FROM orders.order_items WHERE product_id = 42',
  ARRAY['enable_indexscan','enable_bitmapscan','enable_indexonlyscan']);
SELECT pg_temp.comparer(2, 'Index idx_orders_customer (historique d''un client)',
  'SELECT id, status, total_cents, created_at FROM orders.orders WHERE customer_id = 42 ORDER BY created_at DESC LIMIT 20',
  ARRAY['enable_indexscan','enable_bitmapscan','enable_indexonlyscan']);
SELECT pg_temp.comparer(3, 'Index composite idx_orders_status (status, created_at DESC) : commandes à préparer',
  'SELECT id, total_cents, created_at FROM orders.orders WHERE status = ''PREPARING'' ORDER BY created_at DESC LIMIT 20',
  ARRAY['enable_indexscan','enable_bitmapscan','enable_indexonlyscan']);
SELECT pg_temp.comparer(4, 'Index partiel idx_stock_low (produits sous le seuil)',
  'SELECT product_id FROM inventory.stock WHERE quantity - reserved <= reorder_level',
  ARRAY['enable_indexscan','enable_bitmapscan','enable_indexonlyscan']);
SELECT pg_temp.comparer(5, 'Partitionnement mensuel de orders (élagage : CA de novembre)',
  'SELECT count(*), sum(total_cents) FROM orders.orders WHERE created_at >= ''2026-11-01'' AND created_at < ''2026-12-01''',
  ARRAY['enable_partition_pruning']);

\o
\echo
\echo '=== Optimisations PostgreSQL : avant / après (médiane de 7 exécutions) ==='
SELECT num AS "#", optimisation,
       avant_ms AS "avant (ms)", apres_ms AS "après (ms)",
       CASE WHEN apres_ms > 0 THEN round(avant_ms / apres_ms, 1) END AS "gain ×",
       avant_blocs AS "blocs lus avant", apres_blocs AS "blocs lus après",
       CASE WHEN num = 5 THEN part_avant || ' → ' || part_apres || ' partitions' ELSE plan_avant || ' → ' || plan_apres END AS "plan"
FROM resultats ORDER BY num;
