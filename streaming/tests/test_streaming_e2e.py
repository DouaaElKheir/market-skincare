"""
Test de bout en bout du streaming : fichiers JSON (à la place de Kafka) -> Spark -> PostgreSQL.
Vérifie le CHECKPOINT : après un arrêt et un redémarrage, rien n'est perdu ni compté deux fois.
Nécessite une base avec le schéma analytics :
  DATABASE_URL=postgresql://analytics_svc:changeme@localhost:5432/market pytest -q tests/test_streaming_e2e.py
"""
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import config, main

pytestmark = pytest.mark.skipif("DATABASE_URL" not in os.environ, reason="base PostgreSQL de test requise")


def write(folder, events):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{uuid.uuid4().hex}.json"), "w") as f:
        f.write("\n".join(json.dumps(e) for e in events))


def iso(t):
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def order(t, status="PAID", total=1000):
    return {"event_id": str(uuid.uuid4()), "event_type": "order_completed", "event_time": iso(t), "source": "test",
            "version": 1, "order_id": 1, "customer_id": 1, "status": status, "total_cents": total, "items": []}


def click(t, session, action, value=0):
    return {"event_id": str(uuid.uuid4()), "event_type": "click", "event_time": iso(t), "source": "test", "version": 1,
            "session_id": session, "customer_id": 9, "product_id": 1, "action": action, "cart_value_cents": value}


def stock_event(t, available):
    return {"event_id": str(uuid.uuid4()), "event_type": "stock_changed", "event_time": iso(t), "source": "test",
            "version": 1, "change": "CONFIRMED", "order_id": 1, "product_id": 77, "warehouse_id": 3,
            "quantity": available, "reserved": 0, "available": available, "reorder_level": 10}


def run_once(spark):
    """Démarre les requêtes, traite tout ce qui est disponible, puis les arrête (comme un arrêt du conteneur)."""
    queries = main.start_queries(spark)
    for q in queries:
        q.processAllAvailable()
    for q in queries:
        q.processAllAvailable()          # 2e passage : le watermark avancé ferme les sessions terminées
    for q in queries:
        q.stop()


def db(sql):
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        return conn.execute(sql).fetchone()


def test_checkpoint_no_loss_no_double_count(spark, tmp_path):
    config.SOURCE, config.FILES_DIR = "files", str(tmp_path / "in")
    config.CHECKPOINT_DIR, config.TRIGGER = str(tmp_path / "chk"), "1 second"
    config.DATABASE_URL = os.environ["DATABASE_URL"]
    with psycopg.connect(config.DATABASE_URL) as conn:
        conn.execute("TRUNCATE analytics.kpi_window, analytics.clicks_window, analytics.abandoned_carts, analytics.alerts")
    now = datetime.now(timezone.utc).replace(microsecond=0)

    # --- 1er lancement : 10 commandes (8 payées à 10 €, 2 refusées), un stock bas, un panier
    write(f"{config.FILES_DIR}/orders", [order(now + timedelta(seconds=i)) for i in range(8)] +
          [order(now + timedelta(seconds=9), "PAYMENT_FAILED", 30000) for _ in range(2)])
    write(f"{config.FILES_DIR}/stock", [stock_event(now, 2)])
    write(f"{config.FILES_DIR}/clicks", [click(now, "s1", "view"), click(now + timedelta(seconds=2), "s1", "add_to_cart", 15000)])
    run_once(spark)
    assert db("SELECT SUM(orders_total), SUM(orders_paid), SUM(revenue_cents) FROM analytics.kpi_window") == (10, 8, 8000)
    assert db("SELECT COUNT(*) FROM analytics.alerts WHERE type = 'STOCK_LOW'") == (1,)

    # --- « panne » puis redémarrage : 5 nouvelles commandes ; les 10 premières NE DOIVENT PAS être recomptées
    write(f"{config.FILES_DIR}/orders", [order(now + timedelta(seconds=20 + i)) for i in range(5)])
    # un clic 10 minutes plus tard fait avancer le watermark : la visite s1 est terminée -> panier abandonné
    write(f"{config.FILES_DIR}/clicks", [click(now + timedelta(minutes=10), "s2", "view")])
    run_once(spark)
    assert db("SELECT SUM(orders_total), SUM(revenue_cents) FROM analytics.kpi_window") == (15, 13000)
    assert db("SELECT COUNT(*) FROM analytics.alerts WHERE type = 'STOCK_LOW'") == (1,)      # pas de doublon
    assert db("SELECT session_id, cart_value_cents FROM analytics.abandoned_carts") == ("s1", 15000)
    assert db("SELECT COUNT(*) FROM analytics.alerts WHERE type = 'ABANDONED_CART'") == (1,)  # > 100 €
