"""Tests des calculs sur de petites données fixes (Spark en mode batch, sans Kafka)."""
import json

from app import config, transforms
from app.schemas import CLICK, ORDER, STOCK


def raw(spark, events):
    return spark.createDataFrame([(json.dumps(e),) for e in events], ["value"])


def ev(i, t, **kw):
    return {"event_id": f"e{i}", "event_type": "x", "event_time": t, "source": "test", "version": 1, **kw}


def test_parse_drops_invalid(spark):
    df = transforms.parse(raw(spark, [ev(1, "2026-12-03T10:00:01Z", status="PAID"), {"pas": "un événement"}]), ORDER)
    assert df.count() == 1


def test_order_kpis_by_window(spark):
    events = [ev(1, "2026-12-03T10:00:01Z", status="PAID", total_cents=1000),
              ev(2, "2026-12-03T10:00:10Z", status="PAID", total_cents=2500),
              ev(3, "2026-12-03T10:00:20Z", status="PAYMENT_FAILED", total_cents=30000),
              ev(4, "2026-12-03T10:00:45Z", status="CANCELLED", total_cents=500)]     # fenêtre suivante
    rows = {r.window_start.strftime("%H:%M:%S"): r for r in transforms.order_kpis(transforms.parse(raw(spark, events), ORDER)).collect()}
    first, second = rows["10:00:00"], rows["10:00:30"]
    assert (first.orders_total, first.orders_paid, first.orders_failed, first.revenue_cents) == (3, 2, 1, 3500)
    assert (second.orders_total, second.orders_cancelled, second.revenue_cents) == (1, 1, 0)


def test_window_alerts(spark):
    kpis = spark.createDataFrame(
        [("2026-12-03 10:00:00", config.PEAK_ORDERS + 5, 2), ("2026-12-03 10:00:30", 12, 7), ("2026-12-03 10:01:00", 5, 4)],
        "window_start string, orders_total int, orders_failed int").selectExpr(
        "cast(window_start as timestamp) window_start", "orders_total", "orders_failed")
    types = sorted(r.type for r in transforms.window_alerts(kpis).collect())
    # 25 commandes -> pic ; 7/12 refusés -> anomalie ; 4/5 refusés mais trop peu de commandes -> rien
    assert types == ["ORDER_PEAK", "PAYMENT_FAILURE_SPIKE"]


def test_abandoned_cart_detection(spark):
    clicks = [ev(1, "2026-12-03T10:00:00Z", session_id="a", customer_id=1, action="view", cart_value_cents=0),
              ev(2, "2026-12-03T10:00:05Z", session_id="a", customer_id=1, action="add_to_cart", cart_value_cents=12000),
              ev(3, "2026-12-03T10:00:00Z", session_id="b", customer_id=2, action="add_to_cart", cart_value_cents=3000),
              ev(4, "2026-12-03T10:00:30Z", session_id="b", customer_id=2, action="checkout", cart_value_cents=3000),
              ev(5, "2026-12-03T10:00:00Z", session_id="c", customer_id=3, action="view", cart_value_cents=0)]
    ab = transforms.abandoned(transforms.sessions(transforms.parse(raw(spark, clicks), CLICK)))
    assert [r.session_id for r in ab.collect()] == ["a"]                        # b a payé, c n'a pas de panier
    alerts = transforms.abandoned_alerts(ab).collect()
    assert len(alerts) == 1 and "120.00" in alerts[0].message                   # > 100 € -> alerte


def test_stock_low_alert(spark):
    stock = [ev(1, "2026-12-03T10:00:00Z", product_id=7, warehouse_id=4, available=3, reorder_level=10, change="CONFIRMED"),
             ev(2, "2026-12-03T10:00:05Z", product_id=8, warehouse_id=1, available=50, reorder_level=10, change="CONFIRMED"),
             ev(3, "2026-12-03T10:00:06Z", product_id=9, warehouse_id=2, available=0, reorder_level=10, change="CONFIRMED")]
    rows = {r.alert_key.split(":")[1]: r for r in transforms.stock_low_alerts(transforms.parse(raw(spark, stock), STOCK)).collect()}
    assert set(rows) == {"7", "9"} and rows["9"].severity == "critical" and rows["7"].severity == "warning"
