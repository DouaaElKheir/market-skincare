"""Tests de l'organisation du lac et des droits d'accès MinIO."""
from lake import config, init_storage, inspect_lake


def test_les_cinq_zones():
    assert config.ZONES == ["raw", "staging", "curated", "consumption", "quarantine"]
    assert set(init_storage.ZONE_RULES) == set(config.ZONES)


def test_chemins_des_tables():
    assert config.path("raw", "postgres", "orders_orders").endswith("/raw/postgres/orders_orders")


def test_le_schema_auth_n_est_jamais_copie_dans_le_lac():
    assert not any(t.startswith("auth.") for t in config.POSTGRES_TABLES)


def test_le_consommateur_ne_lit_que_consumption():
    stmts = init_storage.POLICIES["lake-consumer"]["Statement"]
    actions = {a for s in stmts for a in s["Action"]}
    assert actions <= {"s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"}     # aucune écriture
    get = next(s for s in stmts if "s3:GetObject" in s["Action"])
    assert get["Resource"] == [f"arn:aws:s3:::{config.BUCKET}/consumption/*"]


def test_le_pipeline_est_limite_au_bucket_du_lac():
    res = init_storage.POLICIES["lake-pipeline"]["Statement"][0]["Resource"]
    assert res == [f"arn:aws:s3:::{config.BUCKET}", f"arn:aws:s3:::{config.BUCKET}/*"]


def test_inventaire_regroupe_les_fichiers_par_table():
    objs = [("raw/LISEZMOI.txt", 10),
            ("raw/postgres/orders_orders/_delta_log/00000.json", 100),
            ("raw/postgres/orders_orders/_ingest_date=2026-12-03/part-0.parquet", 2048),
            ("raw/kafka/events/topic=orders/_ingest_date=2026-12-03/part-0.parquet", 512),
            ("_checkpoints/raw_kafka_events/offsets/0", 5)]
    t = inspect_lake.summarize(objs)
    assert t[("raw", "postgres/orders_orders")] == [2, 2148]
    assert t[("raw", "kafka/events")] == [1, 512]
    assert not any(z == "_checkpoints" for z, _ in t)
