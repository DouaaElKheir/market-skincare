"""Tests de la zone staging : typage, dédoublonnage, contrôles qualité, quarantaine, pseudonymisation."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from pyspark.sql import functions as F

from lake import config, extract, staging, storage
from lake.pseudo import pseudonymize
from lake.quality import check

NOW = datetime.now(timezone.utc)


def raw_snapshot(spark, entity_path, rows):
    df = extract.to_raw(spark, "postgres", "x", [json.dumps(r) for r in rows], "lot", NOW)
    storage.write_snapshot(df, config.path("raw", *entity_path))


def test_pseudonymisation_stable_normalisee_et_secrete(spark):
    df = spark.createDataFrame([("Alice@Mail.com ",), ("alice@mail.com",), ("bob@mail.com",)], "email string")
    codes = [r[0] for r in df.select(pseudonymize(F.col("email"), "cle-1")).collect()]
    assert codes[0] == codes[1]                      # même personne -> même code (on peut encore compter les clients)
    assert codes[0] != codes[2]
    assert len(codes[0]) == 64 and "alice" not in codes[0]
    other = df.select(pseudonymize(F.col("email"), "cle-2")).first()[0]
    assert other != codes[0]                         # sans LA clé secrète, impossible de refaire le calcul


def test_pseudonymisation_refusee_sans_cle(spark):
    with pytest.raises(RuntimeError):
        pseudonymize(F.col("email"), "")


def test_une_valeur_vide_fait_echouer_la_regle(spark):
    df = spark.createDataFrame([(1, 10), (2, None), (3, -5)], "id int, qty int")
    res = check(df, [("quantite_positive", F.col("qty") > 0)], "t")
    assert (res.total, res.n_valid, res.n_rejected) == (3, 1, 2)
    assert res.by_rule == {"quantite_positive": 2}


def test_clients_email_cache_nom_supprime_et_mauvaise_ligne_en_quarantaine(spark, lake):
    raw_snapshot(spark, ("postgres", "orders_customers"), [
        {"id": 1, "name": "Alice Martin", "email": "Alice@Mail.com", "skin_type": "dry", "city": "Paris", "created_at": "2026-11-02T10:00:00.123456+00:00"},
        {"id": 2, "name": "Bob", "email": "pas-un-email", "skin_type": "oily", "city": "Lyon", "created_at": "2026-11-02T10:00:00+00:00"},
        {"id": 3, "name": "Chloé", "email": "chloe@mail.com", "skin_type": "violet", "city": "Lille", "created_at": "2026-11-02T10:00:00+00:00"}])
    res = staging.stage_snapshot(spark, "customers", "tour-1")
    assert (res.n_valid, res.n_rejected) == (1, 2)
    st = storage.read(spark, config.path("staging", "customers"))
    assert "email" not in st.columns and "name" not in st.columns          # minimisation RGPD
    row = st.first()
    assert row.customer_key == spark.range(1).select(pseudonymize(F.lit("alice@mail.com"))).first()[0]
    assert str(row.created_at).startswith("2026-11-02 10:00:00")          # le texte ISO est devenu une vraie date
    q = {r.original and json.loads(r.original)["id"]: list(r.errors) for r in
         storage.read(spark, config.path("quarantine", "customers")).collect()}
    assert q == {2: ["email_valide"], 3: ["type_de_peau_connu"]}           # la raison du rejet est gardée


def test_commande_avec_statut_inconnu_ou_montant_negatif_rejetee(spark, lake):
    raw_snapshot(spark, ("postgres", "orders_orders"), [
        {"id": 1, "customer_id": 1, "status": "PAID", "total_cents": 4500, "idempotency_key": "k", "created_at": "2026-12-01T09:00:00+00:00"},
        {"id": 2, "customer_id": 1, "status": "PERDUE", "total_cents": 100, "idempotency_key": "k", "created_at": "2026-12-01T09:00:00+00:00"},
        {"id": 3, "customer_id": 1, "status": "PAID", "total_cents": -1, "idempotency_key": "k", "created_at": "2026-12-01T09:00:00+00:00"},
        {"id": 4, "customer_id": 1, "status": "PAID", "total_cents": "beaucoup", "idempotency_key": "k", "created_at": "2026-12-01T09:00:00+00:00"}])
    res = staging.stage_snapshot(spark, "orders", "tour-1")
    assert res.n_valid == 1
    assert res.by_rule == {"statut_connu": 1, "montant_positif": 2}         # « beaucoup » n'est pas un nombre -> null -> rejeté


def test_evenements_dedoublonnes_et_controles(spark, lake):
    ev = lambda eid, t, typ="stock_changed": json.dumps({"event_id": eid, "event_type": typ, "event_time": t.isoformat(),
                                                          "source": "inventory", "version": 1, "change": "reserved",
                                                          "product_id": 7, "warehouse_id": 3, "quantity": 50, "reserved": 2})
    rows = [("stock", "7", ev("e1", NOW), 0, 1, NOW), ("stock", "7", ev("e1", NOW), 0, 2, NOW),   # même événement relu
            ("stock", "7", ev("e2", NOW + timedelta(days=2)), 0, 3, NOW),                            # dans le futur
            ("stock", "7", ev("e3", NOW, "inconnu"), 0, 4, NOW),
            ("clicks", "s", '{"event_id": "c1"}', 0, 1, NOW)]
    src = spark.createDataFrame(rows, "topic string, key string, value string, partition int, offset long, timestamp timestamp") \
               .withColumn("key", F.col("key").cast("binary")).withColumn("value", F.col("value").cast("binary"))
    storage.append(extract.kafka_to_raw(src), config.path("raw", "kafka", "events"))
    res = staging.stage_events(spark, "stock", "tour-1")
    assert (res.total, res.n_valid) == (3, 1)                               # e1 une seule fois, e2 et e3 rejetés
    assert res.by_rule == {"heure_pas_dans_le_futur": 1, "type_connu": 1}


def test_avis_note_hors_bornes_rejetee_et_auteur_pseudonymise(spark, lake):
    rows = [("1", "auteur-42", "5", "1.0", "3", "2023-01-05", "Top", "Super crème", "dry", "light", "P1"),
            ("2", "auteur-43", "9", "0.0", "0", "2023-01-06", "Bof", "Note impossible", "oily", "fair", "P1"),
            ("3", "auteur-44", "4", "", "0", "2023-01-07", "Ok", "  ", "oily", "fair", "P2")]
    df = spark.createDataFrame(rows, "row_number string, author_id string, rating string, is_recommended string, "
                               "total_feedback_count string, submission_time string, review_title string, review_text string, "
                               "skin_type string, skin_tone string, product_id string")
    storage.write_snapshot(extract.with_metadata(df, "lot", NOW), config.path("raw", "files", "reviews"))
    res = staging.stage_reviews(spark, "tour-1")
    assert (res.n_valid, res.n_rejected) == (1, 2)
    assert res.by_rule == {"note_entre_1_et_5": 1, "texte_present": 1}
    st = storage.read(spark, config.path("staging", "reviews")).first()
    assert st.author_key != "auteur-42" and "author_id" not in storage.read(spark, config.path("staging", "reviews")).columns
