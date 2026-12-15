"""Livraisons dans le lac : Kafka (topic deliveries) -> raw -> staging -> curated -> consumption.
Pas besoin de base PostgreSQL : on écrit à la main les événements et les commandes du staging."""
import json
from datetime import datetime, timedelta, timezone

from pyspark.sql import functions as F

from lake import config, consumption, curated, extract, staging, storage

BASE = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)


def event(eid, order_id, old, new, when, typ="delivery_updated"):
    return json.dumps({"event_id": eid, "event_type": typ, "event_time": when.isoformat(), "source": "orders", "version": 1,
                       "order_id": order_id, "customer_id": 9, "old_status": old, "new_status": new, "updated_by": "logis@market.test"})


def put_raw(spark, rows):
    src = spark.createDataFrame([("deliveries", str(o), v, 0, i, BASE) for i, (o, v) in enumerate(rows)],
                                "topic string, key string, value string, partition int, offset long, timestamp timestamp") \
               .withColumn("key", F.col("key").cast("binary")).withColumn("value", F.col("value").cast("binary"))
    storage.append(extract.kafka_to_raw(src), config.path("raw", "kafka", "events"))


def test_livraisons_du_evenement_kafka_aux_delais_moyens(spark, lake):
    prepared1, delivered1 = BASE + timedelta(hours=2), BASE + timedelta(hours=26)
    put_raw(spark, [
        (1, event("d1", 1, "PAID", "PREPARING", prepared1)),
        (1, event("d1", 1, "PAID", "PREPARING", prepared1)),                       # même événement relu : gardé une fois
        (1, event("d2", 1, "PREPARING", "DELIVERED", delivered1)),
        (2, event("d3", 2, "PAID", "PREPARING", BASE + timedelta(hours=5))),       # préparée, pas encore livrée
        (3, event("d4", 3, "PAID", "PAYE", BASE + timedelta(hours=5))),            # statut inconnu -> quarantaine
        (3, event("d5", 3, "PAID", "PREPARING", BASE, typ="autre_type"))])         # type inconnu -> quarantaine

    res = staging.stage_events(spark, "deliveries", "tour-1")
    assert (res.total, res.n_valid) == (4, 3)
    assert res.by_rule == {"statut_livraison_connu": 1, "type_connu": 1}

    storage.overwrite(spark.createDataFrame([(1, BASE), (2, BASE)], "id int, created_at timestamp"),
                      config.path("staging", "orders"))
    fact = {r.order_id: r for r in curated.fact_deliveries(spark).collect()}
    assert set(fact) == {1, 2}
    assert (fact[1].delivery_status, fact[1].hours_to_prepare, fact[1].hours_to_deliver) == ("DELIVERED", 2.0, 24.0)
    assert (fact[2].delivery_status, fact[2].delivered_at, fact[2].hours_to_prepare) == ("PREPARING", None, 5.0)

    storage.overwrite(curated.fact_deliveries(spark), config.path("curated", "fact_deliveries"))
    lead = consumption.delivery_lead_times(storage.read(spark, config.path("curated", "fact_deliveries"))).collect()
    assert len(lead) == 1                                                          # seule la commande 1 est livrée
    assert (lead[0].orders_delivered, lead[0].avg_hours_to_prepare, lead[0].avg_hours_to_deliver) == (1, 2.0, 24.0)
