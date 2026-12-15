"""Test de bout en bout du pipeline : vraies données PostgreSQL (seed) -> raw -> staging -> curated -> consumption -> catalogue."""
import csv
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pyspark.sql import functions as F

from lake import catalog, config, extract, ingest_batch, pipeline, storage

SAMPLE = Path(__file__).parent / "reviews_sample.csv"
needs_db = pytest.mark.skipif("LAKE_TEST_DB" not in os.environ, reason="base PostgreSQL de test requise")


def used_product() -> int:
    """Un produit présent dans des lignes de commande (les données du seed sont tirées au hasard)."""
    import psycopg
    with psycopg.connect(os.environ["LAKE_TEST_DB"]) as conn:
        return conn.execute("SELECT product_id FROM orders.order_items ORDER BY product_id LIMIT 1").fetchone()[0]


def fake_catalog(n=2420, missing=(2420,)):
    """Le catalogue (comme MongoDB) ; un produit vendu est retiré pour tester le contrôle de cohérence."""
    sephora_ids = sorted({r["product_id"] for r in csv.DictReader(open(SAMPLE, encoding="utf-8"))})
    docs = []
    for i in range(1, n + 1):
        if i in missing:
            continue
        docs.append(json.dumps({"product_id": i, "sephora_id": sephora_ids[i % len(sephora_ids)] if i <= 50 else f"PX{i}",
                                "name": f"Produit {i}", "brand": "Marque", "category": ["Moisturizers", "Cleansers", "Sunscreen"][i % 3],
                                "price_cents": 1000 + i, "status": "active", "tags": [],
                                "attributes": {"subcategory": "Face", "rating": 4.2}}))
    return docs


@needs_db
def test_pipeline_complet(spark, lake, tmp_path, monkeypatch):
    kaggle = tmp_path / "kaggle"
    kaggle.mkdir()
    shutil.copy(SAMPLE, kaggle / "reviews_1250-end.csv")
    monkeypatch.setattr(config, "KAGGLE_DIR", str(kaggle))
    monkeypatch.setattr(config, "DATABASE_URL", os.environ["LAKE_TEST_DB"])
    missing = used_product()
    monkeypatch.setattr(ingest_batch, "fetch_mongo", lambda *a: fake_catalog(missing=(missing,)))
    monkeypatch.setattr(spark, "stop", lambda: None)

    # Un événement Kafka récent : le produit 1 arrive dans l'entrepôt 1 avec 100 000 unités (après la photo de la base)
    later = datetime.now(timezone.utc) + timedelta(minutes=1)
    ev = json.dumps({"event_id": "e-1", "event_type": "stock_changed", "event_time": later.isoformat(), "source": "inventory",
                     "version": 1, "change": "restock", "product_id": 1, "warehouse_id": 1, "quantity": 100000, "reserved": 0})
    src = spark.createDataFrame([("stock", "1", ev, 0, 1, later)],
                                "topic string, key string, value string, partition int, offset long, timestamp timestamp") \
               .withColumn("key", F.col("key").cast("binary")).withColumn("value", F.col("value").cast("binary"))
    storage.append(extract.kafka_to_raw(src), config.path("raw", "kafka", "events"))
    # Deux événements de livraison sur de vraies commandes du seed : la commande 1 préparée puis livrée
    prep, deliv = datetime.now(timezone.utc) - timedelta(hours=3), datetime.now(timezone.utc) - timedelta(hours=1)
    dev = lambda eid, old, new, t: json.dumps({"event_id": eid, "event_type": "delivery_updated", "event_time": t.isoformat(),
                                               "source": "orders", "version": 1, "order_id": 1, "customer_id": 1,
                                               "old_status": old, "new_status": new})
    dsrc = spark.createDataFrame([("deliveries", "1", dev("dl-1", "PAID", "PREPARING", prep), 0, 1, prep),
                                  ("deliveries", "1", dev("dl-2", "PREPARING", "DELIVERED", deliv), 0, 2, deliv)],
                                 "topic string, key string, value string, partition int, offset long, timestamp timestamp") \
                .withColumn("key", F.col("key").cast("binary")).withColumn("value", F.col("value").cast("binary"))
    storage.append(extract.kafka_to_raw(dsrc), config.path("raw", "kafka", "events"))

    m = pipeline.run_once(spark)

    # staging : les vraies données du seed passent les contrôles
    q = m["quality"]
    assert q["orders"]["total"] >= 5000
    # Vrai défaut trouvé par le contrôle qualité : le seed crée quelques commandes datées plus tard dans la journée
    assert set(q["orders"]["by_rule"]) <= {"date_pas_dans_le_futur"}
    assert q["customers"]["valid"] == 500
    # curated : les lignes du produit absent du catalogue sont en quarantaine, avec la raison
    assert q["fact_order_lines"]["by_rule"] == {"produit_connu_du_catalogue": q["fact_order_lines"]["rejected"]}
    assert q["fact_order_lines"]["rejected"] >= 1
    fact = storage.read(spark, config.path("curated", "fact_order_lines"))
    assert fact.filter(f"product_id = {missing}").count() == 0
    assert {"customer_key", "email", "name"}.isdisjoint(fact.columns)
    # dim_customer : pseudonymisé
    cust = storage.read(spark, config.path("curated", "dim_customer"))
    assert "email" not in cust.columns and cust.select("customer_key").distinct().count() == 500
    # stock : l'événement Kafka plus récent que la photo l'emporte
    s1 = storage.read(spark, config.path("curated", "stock_current")).filter("product_id = 1").first()
    assert (s1.quantity, s1.source) == (100000, "evenement_kafka")
    # consumption : remplissage et alerte au-dessus de 90 % (l'entrepôt 1 déborde à cause de l'événement)
    fill = {w["warehouse_id"]: w for w in m["fill"]}
    assert fill[1]["is_alert"] and fill[1]["fill_rate"] > 0.9
    assert all(w["is_alert"] == (w["fill_rate"] > 0.9) for w in m["fill"])
    # chiffre d'affaires du lac = celui de la base pour les commandes payées (aux lignes en quarantaine près)
    total_lake = storage.read(spark, config.path("consumption", "sales_by_day_category")).agg(F.sum("revenue_cents")).first()[0]
    assert total_lake == fact.filter("is_paid").agg(F.sum("line_total_cents")).first()[0]
    top = storage.read(spark, config.path("consumption", "top_products"))
    assert top.count() == 20
    # livraisons : la commande 1 apparaît, livrée, avec ses délais
    d1 = storage.read(spark, config.path("curated", "fact_deliveries")).filter("order_id = 1").first()
    assert d1.delivery_status == "DELIVERED" and abs(d1.hours_to_deliver - 2.0) < 0.02
    assert storage.read(spark, config.path("consumption", "delivery_lead_times")).count() >= 1
    # prévision de rupture : une ligne par produit en stock, et les produits menacés partent vers Prometheus
    fc = storage.read(spark, config.path("consumption", "stockout_forecast"))
    assert fc.count() == storage.read(spark, config.path("curated", "stock_current")).count()
    assert sum(m["forecast"]["counts"].values()) == fc.count()
    assert all(p["risk"] in ("CRITIQUE", "ELEVE") for p in m["forecast"]["top"])
    # catalogue publié
    cat = json.loads((lake / "consumption" / "catalogue" / "catalogue.json").read_text())
    tables = {(t["zone"], t["table"]) for t in cat["tables"]}
    assert ("curated", "fact_order_lines") in tables and ("consumption", "delivery_lead_times") in tables and len(tables) >= 28
    md = (lake / "consumption" / "catalogue" / "catalogue.md").read_text()
    assert "pseudonymisé" in md and "## Zone consumption" in md

    # relancer le pipeline : pas de doublon (historique horaire mis à jour par MERGE)
    pipeline.run_once(spark)
    hist = storage.read(spark, config.path("consumption", "warehouse_fill_history"))
    assert hist.count() == 4
    assert storage.read(spark, config.path("staging", "orders")).count() == q["orders"]["valid"]

    # la démo « show » s'exécute sur ce lac
    from lake import show
    monkeypatch.setattr(show, "get_spark", lambda name: spark)
    show.main()


def test_metriques_envoyees_au_pushgateway(monkeypatch):
    import prometheus_client
    from lake import pipeline
    sent = {}
    monkeypatch.setattr(config, "PUSHGATEWAY_URL", "pushgateway:9091")
    monkeypatch.setattr(prometheus_client, "push_to_gateway",
                        lambda url, job, registry: sent.update(url=url, job=job, text=prometheus_client.generate_latest(registry).decode()))
    pipeline.push_metrics({"durations": {"staging": 12.5}, "rows": {("curated", "dim_product"): 2419},
                           "quality": {"orders": {"valid_ratio": 0.998, "rejected": 11}},
                           "fill": [{"warehouse": "Entrepôt Lille", "fill_rate": 0.951}],
                           "forecast": {"counts": {"CRITIQUE": 2, "OK": 5},
                                        "top": [{"product_id": 7, "warehouse_id": 3, "risk": "CRITIQUE", "available": 4,
                                                 "daily_rate": 1.26, "days_left": 3.2}]}})
    assert sent["job"] == "lake_pipeline"
    t = sent["text"]
    assert 'lake_warehouse_fill_ratio{warehouse="Entrepôt Lille"} 0.951' in t
    assert 'lake_quarantine_rows{table="orders"} 11.0' in t
    assert 'lake_stage_duration_seconds{stage="staging"} 12.5' in t
    assert 'lake_stockout_products{risk="CRITIQUE"} 2.0' in t
    assert 'lake_stockout_days_left{available="4",daily_rate="1.26",product_id="7",risk="CRITIQUE",warehouse_id="3"} 3.2' in t
    assert "lake_last_success_timestamp_seconds" in t
