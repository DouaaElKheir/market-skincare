"""Tests de la zone raw : la donnée est gardée intacte, tracée, et une relance ne crée pas de doublon."""
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from lake import config, extract, ingest_batch, storage

NOW = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)
SAMPLE = Path(__file__).parent / "reviews_sample.csv"


def test_to_raw_garde_la_ligne_intacte_et_ajoute_la_tracabilite(spark):
    payloads = ['{"id": 1, "email": "Alice@Mail.com ", "total_cents": 4500}']
    row = extract.to_raw(spark, "postgres", "orders.orders", payloads, "lot-1", NOW).first()
    assert row.payload == payloads[0]                     # rien n'est corrigé en raw (ni la majuscule, ni l'espace)
    assert (row.source, row.entity, row._batch_id) == ("postgres", "orders.orders", "lot-1")
    assert str(row._ingest_date) == "2026-12-03"


def test_relancer_le_meme_jour_remplace_la_photo_sans_doublon(spark, lake):
    p = config.path("raw", "postgres", "orders_orders")
    v1 = extract.to_raw(spark, "postgres", "orders.orders", ['{"id": 1}', '{"id": 2}'], "lot-1", NOW)
    v2 = extract.to_raw(spark, "postgres", "orders.orders", ['{"id": 1}', '{"id": 2}', '{"id": 3}'], "lot-2", NOW)
    storage.write_snapshot(v1, p)
    storage.write_snapshot(v2, p)
    df = storage.read(spark, p)
    assert df.count() == 3                                 # pas 5 : la photo du jour a été remplacée
    assert {r._batch_id for r in df.collect()} == {"lot-2"}


def test_un_autre_jour_s_ajoute_a_l_historique(spark, lake):
    p = config.path("raw", "postgres", "orders_orders")
    storage.write_snapshot(extract.to_raw(spark, "postgres", "o", ['{"id": 1}'], "a", NOW), p)
    storage.write_snapshot(extract.to_raw(spark, "postgres", "o", ['{"id": 1}', '{"id": 2}'], "b",
                                          NOW.replace(day=4)), p)
    days = {str(r._ingest_date): 0 for r in storage.read(spark, p).collect()}
    assert set(days) == {"2026-12-03", "2026-12-04"}       # les deux photos sont gardées


def test_photo_vide_rien_n_est_ecrit(spark, lake):
    p = config.path("raw", "postgres", "vide")
    assert storage.write_snapshot(extract.to_raw(spark, "postgres", "x", [], "a", NOW), p) == 0
    assert not storage.exists(spark, p)


@pytest.mark.skipif("LAKE_TEST_DB" not in os.environ, reason="base PostgreSQL de test requise")
def test_fetch_postgres_vraie_base():
    rows = extract.fetch_postgres(os.environ["LAKE_TEST_DB"], "orders.orders")
    assert len(rows) >= 5000
    first = json.loads(rows[0])
    assert {"id", "customer_id", "status", "total_cents", "created_at"} <= set(first)


def test_fetch_mongo_sans_id_interne(monkeypatch):
    import mongomock
    import pymongo
    client = mongomock.MongoClient()
    client["market"]["catalog"].insert_many([
        {"product_id": 1, "name": "Crème", "indexed_at": NOW}, {"product_id": 2, "name": "Sérum"}])
    monkeypatch.setattr(pymongo, "MongoClient", lambda *a, **k: client)
    client.close = lambda: None
    docs = [json.loads(d) for d in extract.fetch_mongo("x", "market", "catalog")]
    assert [d["product_id"] for d in docs] == [1, 2]
    assert "_id" not in docs[0]                              # l'identifiant interne MongoDB n'a pas de sens hors de Mongo
    assert docs[0]["name"] == "Crème" and docs[0]["indexed_at"].startswith("2026-12-03")


def test_avis_kaggle_lus_en_texte_y_compris_les_retours_a_la_ligne(spark, tmp_path):
    d = tmp_path / "kaggle"
    d.mkdir()
    shutil.copy(SAMPLE, d / "reviews_test.csv")
    with open(d / "reviews_test.csv", "a", encoding="utf-8") as f:   # un avis sur 2 lignes, avec des guillemets
        f.write('99,123,4,1.0,,0,0,0,2023-01-05,"Super crème.\nJe dis ""wow"".",Top,light,brown,dry,black,P1,Crème,Marque,25.0\n')
    df = extract.read_reviews(spark, str(d))
    assert df.count() == 31                                 # 30 lignes du vrai fichier + 1 sur 2 lignes
    assert all(t == "string" for c, t in df.dtypes)         # aucune conversion en raw
    last = df.filter("row_number = '99'").first()
    assert last.review_text == 'Super crème.\nJe dis "wow".'
    assert last._source_file == "reviews_test.csv"


def test_kafka_to_raw_garde_le_message_et_sa_position(spark):
    from datetime import datetime as dt
    src = spark.createDataFrame(
        [("orders", b"42", b'{"event_type": "order_completed"}', 1, 17, dt(2026, 12, 3, 14, 0))],
        "topic string, key binary, value binary, partition int, offset long, timestamp timestamp")
    r = extract.kafka_to_raw(src).first()
    assert (r.topic, r.key, r.partition, r.offset) == ("orders", "42", 1, 17)
    assert r.payload == '{"event_type": "order_completed"}'
    assert str(r._ingest_date) == "2026-12-03"


def test_ingestion_batch_complete_et_relance_idempotente(spark, lake, tmp_path, monkeypatch):
    kaggle = tmp_path / "kaggle"
    kaggle.mkdir()
    shutil.copy(SAMPLE, kaggle / "reviews_0-250.csv")
    monkeypatch.setattr(config, "KAGGLE_DIR", str(kaggle))
    monkeypatch.setattr(ingest_batch, "get_spark", lambda name: spark)
    monkeypatch.setattr(spark, "stop", lambda: None)
    monkeypatch.setattr(ingest_batch, "fetch_postgres", lambda dsn, t: [json.dumps({"table": t, "id": i}) for i in range(3)])
    monkeypatch.setattr(ingest_batch, "fetch_mongo", lambda *a: ['{"product_id": 1}', '{"product_id": 2}'])

    report = ingest_batch.main([])
    assert report["postgres/orders.orders"][0] == 3
    assert report["mongo/catalog"][0] == 2
    assert report["files/reviews"][0] == 30

    report2 = ingest_batch.main([])                          # relance le même jour
    assert "files/reviews" not in report2                    # fichiers déjà chargés : ignorés
    assert storage.read(spark, ingest_batch.raw_path_for("orders.orders")).count() == 3   # pas de doublon
