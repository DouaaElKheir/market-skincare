"""Zone CURATED : les tables de staging sont reliées entre elles pour former des tables métier fiables.

- dim_product      : un produit + sa note moyenne calculée à partir des avis clients
- dim_customer     : un client pseudonymisé (code, type de peau, ville) — ni nom ni email
- fact_order_lines : une ligne par produit commandé, avec la commande, le client et le produit
- stock_current    : le stock actuel de chaque produit = photo de la base + événements Kafka plus récents
- warehouse_fill   : le remplissage de chaque entrepôt (stock ÷ capacité)
- fact_deliveries  : une ligne par commande suivie en livraison : quand elle a été préparée puis livrée, et les délais

Contrôle de cohérence entre sources : une ligne de commande dont le produit n'existe pas dans le catalogue
(ou le client n'existe pas) part en quarantaine.
"""
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from . import config, storage
from .quality import QualityResult, check, to_quarantine

PAID_STATUSES = ["PAID", "PREPARING", "DELIVERED"]      # commandes payées (chiffre d'affaires)


def st(spark: SparkSession, name: str) -> DataFrame:
    return storage.read(spark, config.path("staging", name))


def dim_product(spark: SparkSession) -> DataFrame:
    products = st(spark, "catalog")
    if storage.exists(spark, config.path("staging", "reviews")):
        stats = st(spark, "reviews").groupBy("sephora_id").agg(
            F.round(F.avg("rating"), 2).alias("avg_review_rating"),
            F.count("*").alias("n_reviews"),
            F.round(F.avg(F.col("is_recommended").cast("int")), 2).alias("recommend_ratio"))
    else:
        stats = spark.createDataFrame([], "sephora_id STRING, avg_review_rating DOUBLE, n_reviews LONG, recommend_ratio DOUBLE")
    return (products.join(stats, "sephora_id", "left")
            .select("product_id", "sephora_id", "name", "brand", "category",
                    F.col("attributes.subcategory").alias("subcategory"), "price_cents", "status",
                    "avg_review_rating", F.coalesce("n_reviews", F.lit(0)).alias("n_reviews"), "recommend_ratio"))


def dim_customer(spark: SparkSession) -> DataFrame:
    return st(spark, "customers").select(F.col("id").alias("customer_id"), "customer_key", "skin_type", "city",
                                         "created_at")


def fact_order_lines(spark: SparkSession, products: DataFrame, customers: DataFrame, run_id: str):
    items, orders = st(spark, "order_items"), st(spark, "orders")
    lines = (items.join(orders.select(F.col("id").alias("order_id"), "customer_id", "status",
                                      F.col("created_at").alias("order_created")), "order_id", "inner")
             .join(products.select("product_id", F.col("name").alias("product_name"), "brand", "category")
                   .withColumn("_product_found", F.lit(True)), "product_id", "left")
             .join(customers.select("customer_id", "skin_type", "city").withColumn("_customer_found", F.lit(True)),
                   "customer_id", "left"))
    res = check(lines, [("produit_connu_du_catalogue", F.col("_product_found")),
                        ("client_connu", F.col("_customer_found"))], "fact_order_lines")
    fact = (res.valid.drop("_product_found", "_customer_found")
            .select("order_id", F.col("id").alias("line_id"), "order_created",
                    F.to_date("order_created").alias("order_date"), "status",
                    F.col("status").isin(PAID_STATUSES).alias("is_paid"),
                    "customer_id", "skin_type", "city", "product_id", "product_name", "brand", "category",
                    "quantity", "unit_price_cents",
                    (F.col("quantity") * F.col("unit_price_cents")).alias("line_total_cents")))
    if res.n_rejected:
        storage.append(to_quarantine(res.rejected, "fact_order_lines", run_id,
                                     F.to_json(F.struct("order_id", "product_id", "customer_id"))),
                       config.path("quarantine", "fact_order_lines"), partition_by="_run_date")
    return fact, res


def stock_current(spark: SparkSession) -> DataFrame:
    """Photo de la base (heure de la photo) + événements stock_changed : pour chaque produit, la valeur la plus récente.

    C'est le chemin « temps réel » du lac : Kafka -> raw -> staging -> curated. Entre deux photos de la base,
    le stock suit les événements.
    """
    snap = st(spark, "stock").select("product_id", "warehouse_id", "quantity", "reserved",
                                     F.col("_ingested_at").alias("as_of"), F.lit("photo_base").alias("source"))
    if storage.exists(spark, config.path("staging", "events_stock")):
        ev = st(spark, "events_stock").select("product_id", "warehouse_id", "quantity", "reserved",
                                              F.col("event_time").alias("as_of"), F.lit("evenement_kafka").alias("source"))
        snap = snap.unionByName(ev)
    w = Window.partitionBy("product_id").orderBy(F.col("as_of").desc())
    return snap.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def warehouse_fill(spark: SparkSession, stock: DataFrame) -> DataFrame:
    wh = st(spark, "warehouses")
    return (stock.groupBy("warehouse_id").agg(F.sum("quantity").alias("units"), F.count("*").alias("products"),
                                              F.max("as_of").alias("as_of"))
            .join(wh.select(F.col("id").alias("warehouse_id"), F.col("name").alias("warehouse"), "capacity_units"),
                  "warehouse_id", "right")
            .fillna({"units": 0, "products": 0})
            .withColumn("fill_rate", F.round(F.col("units") / F.col("capacity_units"), 4))
            .withColumn("is_alert", F.col("fill_rate") > F.lit(config.FILL_ALERT_THRESHOLD)))


def fact_deliveries(spark: SparkSession) -> DataFrame:
    """Une ligne par commande : événements delivery_updated (Kafka) + date de création de la commande (base).

    prepared_at / delivered_at : heure de la première étape PREPARING / DELIVERED (null tant qu'elle n'a pas eu lieu).
    Délais en heures : commande -> préparation, puis préparation -> livraison.
    """
    steps = st(spark, "events_deliveries").groupBy("order_id").agg(
        F.max("customer_id").alias("customer_id"),
        F.min(F.when(F.col("new_status") == "PREPARING", F.col("event_time"))).alias("prepared_at"),
        F.min(F.when(F.col("new_status") == "DELIVERED", F.col("event_time"))).alias("delivered_at"))
    orders = st(spark, "orders").select(F.col("id").alias("order_id"), F.col("created_at").alias("order_created"))
    hours = lambda a, b: F.round((F.col(b).cast("long") - F.col(a).cast("long")) / 3600, 2)
    return (steps.join(orders, "order_id", "left")
            .withColumn("hours_to_prepare", hours("order_created", "prepared_at"))
            .withColumn("hours_to_deliver", hours("prepared_at", "delivered_at"))
            .withColumn("delivery_status", F.when(F.col("delivered_at").isNotNull(), "DELIVERED").otherwise("PREPARING"))
            .select("order_id", "customer_id", "order_created", "prepared_at", "delivered_at",
                    "hours_to_prepare", "hours_to_deliver", "delivery_status"))


def run(spark: SparkSession, run_id: str) -> dict:
    products, customers = dim_product(spark), dim_customer(spark)
    counts = {"dim_product": storage.overwrite(products, config.path("curated", "dim_product")),
              "dim_customer": storage.overwrite(customers, config.path("curated", "dim_customer"))}
    fact, res = fact_order_lines(spark, products, customers, run_id)
    counts["fact_order_lines"] = storage.overwrite(fact, config.path("curated", "fact_order_lines"))
    stock = stock_current(spark)
    counts["stock_current"] = storage.overwrite(stock, config.path("curated", "stock_current"))
    counts["warehouse_fill"] = storage.overwrite(warehouse_fill(spark, stock), config.path("curated", "warehouse_fill"))
    if storage.exists(spark, config.path("staging", "events_deliveries")):
        counts["fact_deliveries"] = storage.overwrite(fact_deliveries(spark), config.path("curated", "fact_deliveries"))
    return {"counts": counts, "quality": res}
