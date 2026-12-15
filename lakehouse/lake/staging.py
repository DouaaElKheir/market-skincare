"""Zone STAGING : la donnée brute devient typée, dédoublonnée, contrôlée et pseudonymisée.

Pour chaque table : raw (texte JSON) -> typage (schéma explicite) -> dédoublonnage -> contrôles qualité
-> lignes correctes en staging, lignes rejetées en quarantaine (avec la raison).
"""
from datetime import datetime, timedelta, timezone

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from . import config, storage
from .pseudo import pseudonymize
from .quality import QualityResult, check, to_quarantine

SKIN_TYPES = ["normal", "dry", "oily", "combination"]
ORDER_STATUSES = ["PENDING", "PAID", "PREPARING", "PAYMENT_FAILED", "DELIVERED", "CANCELLED"]
EMAIL_REGEX = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

# ---------------------------------------------------------------- les tables venant des bases (photo du jour)
# Pour chacune : où la lire en raw, son schéma (types), sa clé, ses règles qualité.
SNAPSHOTS = {
    "customers": dict(
        raw=("postgres", "orders_customers"),
        schema="id INT, name STRING, email STRING, skin_type STRING, city STRING, created_at TIMESTAMP",
        key=["id"],
        rules=lambda c: [("id_present", c.id.isNotNull()),
                         ("email_valide", c.email.rlike(EMAIL_REGEX)),
                         ("type_de_peau_connu", c.skin_type.isin(SKIN_TYPES) | c.skin_type.isNull())]),
    "orders": dict(
        raw=("postgres", "orders_orders"),
        schema="id INT, customer_id INT, status STRING, total_cents INT, idempotency_key STRING, created_at TIMESTAMP",
        key=["id"],
        rules=lambda c: [("id_present", c.id.isNotNull()),
                         ("client_present", c.customer_id.isNotNull()),
                         ("statut_connu", c.status.isin(ORDER_STATUSES)),
                         ("montant_positif", c.total_cents >= 0),
                         ("date_pas_dans_le_futur", c.created_at <= F.current_timestamp() + F.expr("INTERVAL 5 MINUTES"))]),
    "order_items": dict(
        raw=("postgres", "orders_order_items"),
        schema="id INT, order_id INT, order_created_at TIMESTAMP, product_id INT, quantity INT, unit_price_cents INT",
        key=["id"],
        rules=lambda c: [("commande_presente", c.order_id.isNotNull()),
                         ("produit_present", c.product_id.isNotNull()),
                         ("quantite_positive", c.quantity > 0),
                         ("prix_positif", c.unit_price_cents >= 0)]),
    "warehouses": dict(
        raw=("postgres", "inventory_warehouses"),
        schema="id INT, name STRING, capacity_units INT",
        key=["id"],
        rules=lambda c: [("nom_present", F.length(F.trim(c.name)) > 0),
                         ("capacite_positive", c.capacity_units > 0)]),
    "stock": dict(
        raw=("postgres", "inventory_stock"),
        schema="product_id INT, warehouse_id INT, quantity INT, reserved INT, reorder_level INT",
        key=["product_id"],
        rules=lambda c: [("entrepot_present", c.warehouse_id.isNotNull()),
                         ("quantite_positive_ou_nulle", c.quantity >= 0),
                         ("reserve_coherente", (c.reserved >= 0) & (c.reserved <= c.quantity))]),
    "payments": dict(
        raw=("postgres", "payments_payments"),
        schema="id INT, order_id INT, amount_cents INT, status STRING, created_at TIMESTAMP",
        key=["order_id"],
        rules=lambda c: [("montant_positif", c.amount_cents > 0),
                         ("statut_connu", c.status.isin("ACCEPTED", "REFUSED"))]),
    "catalog": dict(
        raw=("mongo", "catalog"),
        schema=("product_id INT, sephora_id STRING, name STRING, brand STRING, category STRING, price_cents INT, "
                "status STRING, tags ARRAY<STRING>, "
                "attributes STRUCT<subcategory: STRING, size: STRING, rating: DOUBLE, reviews: INT, loves_count: INT>"),
        key=["product_id"],
        rules=lambda c: [("id_present", c.product_id.isNotNull()),
                         ("nom_present", F.length(F.trim(c.name)) > 0),
                         ("prix_positif", c.price_cents > 0),
                         ("statut_connu", c.status.isin("active", "inactive"))]),
}

# ---------------------------------------------------------------- les événements Kafka
EVENT_SCHEMAS = {
    "orders": ("event_id STRING, event_type STRING, event_time TIMESTAMP, source STRING, version INT, "
               "order_id INT, customer_id INT, status STRING, total_cents INT, "
               "items ARRAY<STRUCT<product_id: INT, quantity: INT, unit_price_cents: INT>>"),
    "stock": ("event_id STRING, event_type STRING, event_time TIMESTAMP, source STRING, version INT, change STRING, "
              "order_id INT, product_id INT, warehouse_id INT, quantity INT, reserved INT, available INT, reorder_level INT"),
    "deliveries": ("event_id STRING, event_type STRING, event_time TIMESTAMP, source STRING, version INT, "
                   "order_id INT, customer_id INT, old_status STRING, new_status STRING, updated_by STRING"),
    "clicks": ("event_id STRING, event_type STRING, event_time TIMESTAMP, source STRING, version INT, "
               "session_id STRING, customer_id INT, product_id INT, action STRING, cart_value_cents INT"),
}
EVENT_TYPES = {"orders": ["order_completed"], "stock": ["stock_changed"],
               "deliveries": ["delivery_updated"], "clicks": ["click"]}


def latest_photo(df: DataFrame) -> DataFrame:
    """La photo la plus récente (dernier jour d'ingestion)."""
    last = df.agg(F.max("_ingest_date")).first()[0]
    return df.filter(F.col("_ingest_date") == F.lit(last))


def dedup(df: DataFrame, key: list[str], order_col: str = "_ingested_at") -> DataFrame:
    """Si une clé apparaît plusieurs fois, on garde la version la plus récente."""
    w = Window.partitionBy(*key).orderBy(F.col(order_col).desc_nulls_last())
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def parse(df: DataFrame, schema: str) -> DataFrame:
    """Texte JSON -> colonnes typées. Une valeur au mauvais type devient null (et sera rejetée par les règles)."""
    return df.select(F.from_json("payload", schema).alias("d"), "payload", "_batch_id", "_ingested_at") \
             .select("d.*", "payload", "_batch_id", "_ingested_at")


def finish(res: QualityResult, name: str, run_id: str, original_col: str = "payload") -> QualityResult:
    """Écrit les lignes correctes en staging et les rejetées en quarantaine."""
    storage.overwrite(res.valid.drop("payload"), config.path("staging", name))
    if res.n_rejected:
        storage.append(to_quarantine(res.rejected, name, run_id, F.col(original_col)),
                       config.path("quarantine", name), partition_by="_run_date")
    return res


def stage_snapshot(spark: SparkSession, name: str, run_id: str) -> QualityResult:
    cfg = SNAPSHOTS[name]
    raw = latest_photo(storage.read(spark, config.path("raw", *cfg["raw"])))
    df = dedup(parse(raw, cfg["schema"]), cfg["key"])
    res = check(df, cfg["rules"](df), name)
    if name == "customers":
        # Pseudonymisation dès staging : l'email devient un code, le nom est supprimé (minimisation RGPD).
        # (Les lignes rejetées gardent l'original en quarantaine : zone réservée aux pipelines, comme raw.)
        res.valid = res.valid.withColumn("customer_key", pseudonymize(F.col("email"))).drop("email", "name")
    return finish(res, name, run_id)


def stage_events(spark: SparkSession, topic: str, run_id: str) -> QualityResult:
    path = config.path("raw", "kafka", "events")
    raw = storage.read(spark, path).filter(F.col("topic") == topic)
    df = raw.select(F.from_json("payload", EVENT_SCHEMAS[topic]).alias("d"), "payload",
                    F.col("partition").alias("kafka_partition"), F.col("offset").alias("kafka_offset")) \
            .select("d.*", "payload", "kafka_partition", "kafka_offset")
    df = dedup(df, ["event_id"], "kafka_offset")           # un même événement relu 2 fois n'est gardé qu'une fois
    rules = [("event_id_present", F.col("event_id").isNotNull()),
             ("type_connu", F.col("event_type").isin(EVENT_TYPES[topic])),
             ("heure_lisible", F.col("event_time").isNotNull()),
             ("heure_pas_dans_le_futur", F.col("event_time") <= F.current_timestamp() + F.expr("INTERVAL 5 MINUTES"))]
    if topic == "deliveries":
        rules.append(("statut_livraison_connu", F.col("new_status").isin("PREPARING", "DELIVERED")))
    res = check(df, rules, f"events_{topic}")
    res.valid = res.valid.withColumn("event_date", F.to_date("event_time"))
    return finish(res, f"events_{topic}", run_id)


def stage_reviews(spark: SparkSession, run_id: str) -> QualityResult | None:
    path = config.path("raw", "files", "reviews")
    if not storage.exists(spark, path):
        return None
    raw = storage.read(spark, path)
    original = F.to_json(F.struct(*[c for c in raw.columns if not c.startswith("_")]))
    df = raw.select(
        original.alias("payload"),
        pseudonymize(F.col("author_id")).alias("author_key"),          # l'auteur de l'avis : pseudonymisé
        F.col("product_id").alias("sephora_id"),
        # try_cast : une valeur illisible (ex. vide) devient null au lieu de faire planter Spark (mode ANSI de Spark 4)
        F.col("rating").try_cast("int").alias("rating"),
        (F.col("is_recommended").try_cast("double") == 1).alias("is_recommended"),
        F.col("total_feedback_count").try_cast("int").alias("total_feedback_count"),
        F.to_date(F.try_to_timestamp(F.col("submission_time"), F.lit("yyyy-MM-dd"))).alias("submission_date"),
        F.col("review_title"), F.col("review_text"), F.col("skin_type"), F.col("skin_tone"),
        F.col("_ingested_at"))
    df = dedup(df, ["author_key", "sephora_id", "submission_date", "review_title"])
    rules = [("produit_present", F.col("sephora_id").isNotNull()),
             ("note_entre_1_et_5", F.col("rating").between(1, 5)),
             ("date_lisible", F.col("submission_date").isNotNull()),
             ("texte_present", F.length(F.trim(F.col("review_text"))) > 0)]
    return finish(check(df, rules, "reviews"), "reviews", run_id)


def run(spark: SparkSession, run_id: str) -> list[QualityResult]:
    results = [stage_snapshot(spark, name, run_id) for name in SNAPSHOTS
               if storage.exists(spark, config.path("raw", *SNAPSHOTS[name]["raw"]))]
    if storage.exists(spark, config.path("raw", "kafka", "events")):
        results += [stage_events(spark, t, run_id) for t in EVENT_SCHEMAS]
    r = stage_reviews(spark, run_id)
    if r:
        results.append(r)
    return results
