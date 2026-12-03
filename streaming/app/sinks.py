"""
Écriture des résultats dans PostgreSQL (schéma analytics), micro-lot par micro-lot (foreachBatch).

EXACTLY-ONCE côté résultat : toutes les écritures sont IDEMPOTENTES.
  - fenêtres : UPSERT sur window_start -> on écrit la valeur COMPLÈTE de la fenêtre ; rejouer un lot réécrit
    exactement la même valeur, sans jamais additionner deux fois ;
  - alertes et paniers : clé unique + ON CONFLICT DO NOTHING -> une même alerte n'est jamais créée deux fois.
Si Spark plante en plein milieu d'un lot, il rejoue ce lot au redémarrage (grâce au checkpoint) : sans danger.
"""
import json
import logging

import psycopg

from app import config, transforms

log = logging.getLogger("streaming.sinks")


def _rows(df, columns):
    # Les résultats d'un micro-lot sont petits (quelques fenêtres, quelques alertes) : on les ramène au driver
    return [tuple(r[c] for c in columns) for r in df.select(*columns).collect()]


def _execute(sql, rows):
    if not rows:
        return 0
    with psycopg.connect(config.DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
    return len(rows)


def _insert_alerts(alerts_df):
    rows = _rows(alerts_df, ["alert_key", "type", "severity", "message", "details", "event_time"])
    n = _execute("""INSERT INTO analytics.alerts (alert_key, type, severity, message, details, event_time)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s) ON CONFLICT (alert_key) DO NOTHING""", rows)
    if n:
        log.info("%d alerte(s) traitée(s)", n)


def write_kpis(batch_df, batch_id):
    cols = ["window_start", "window_end", "orders_total", "orders_paid", "orders_failed", "orders_cancelled", "revenue_cents"]
    n = _execute("""INSERT INTO analytics.kpi_window
                      (window_start, window_end, orders_total, orders_paid, orders_failed, orders_cancelled, revenue_cents, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (window_start) DO UPDATE SET
                      orders_total = EXCLUDED.orders_total, orders_paid = EXCLUDED.orders_paid,
                      orders_failed = EXCLUDED.orders_failed, orders_cancelled = EXCLUDED.orders_cancelled,
                      revenue_cents = EXCLUDED.revenue_cents, updated_at = now()""", _rows(batch_df, cols))
    _insert_alerts(transforms.window_alerts(batch_df))
    log.info("lot %s : %d fenêtre(s) de commandes mise(s) à jour", batch_id, n)


def write_clicks(batch_df, batch_id):
    cols = ["window_start", "window_end", "views", "add_to_cart", "checkouts"]
    _execute("""INSERT INTO analytics.clicks_window (window_start, window_end, views, add_to_cart, checkouts, updated_at)
                VALUES (%s, %s, %s, %s, %s, now())
                ON CONFLICT (window_start) DO UPDATE SET views = EXCLUDED.views, add_to_cart = EXCLUDED.add_to_cart,
                  checkouts = EXCLUDED.checkouts, updated_at = now()""", _rows(batch_df, cols))


def write_abandoned(batch_df, batch_id):
    ab = transforms.abandoned(batch_df)
    cols = ["session_id", "customer_id", "cart_value_cents", "session_start", "session_end"]
    _execute("""INSERT INTO analytics.abandoned_carts (session_id, customer_id, cart_value_cents, session_start, session_end)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (session_id) DO NOTHING""", _rows(ab, cols))
    _insert_alerts(transforms.abandoned_alerts(ab))


def write_stock_alerts(batch_df, batch_id):
    _insert_alerts(transforms.stock_low_alerts(batch_df))
