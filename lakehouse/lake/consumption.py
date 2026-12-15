"""Zone CONSUMPTION : les indicateurs prêts à afficher, calculés à partir de curated.

Seule zone lisible par le compte consommateur (tableaux de bord, analystes).
"""
from datetime import datetime, timezone

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from . import config, storage


def cur(spark: SparkSession, name: str) -> DataFrame:
    return storage.read(spark, config.path("curated", name))


def sales_by_day_category(fact: DataFrame) -> DataFrame:
    """Ventes payées par jour et par catégorie (Moisturizers, Cleansers...)."""
    return (fact.filter("is_paid").groupBy("order_date", "category")
            .agg(F.countDistinct("order_id").alias("orders"), F.sum("quantity").alias("units"),
                 F.sum("line_total_cents").alias("revenue_cents"))
            .orderBy("order_date", "category"))


def sales_by_skin_type(fact: DataFrame) -> DataFrame:
    """Quelles catégories achètent les peaux sèches, grasses, mixtes, normales ? (question métier skincare)"""
    return (fact.filter("is_paid").groupBy("skin_type", "category")
            .agg(F.countDistinct("customer_id").alias("customers"), F.sum("quantity").alias("units"),
                 F.sum("line_total_cents").alias("revenue_cents"))
            .orderBy("skin_type", F.desc("revenue_cents")))


def top_products(fact: DataFrame, products: DataFrame, n: int = 20) -> DataFrame:
    """Les 20 produits qui rapportent le plus, avec leur note moyenne dans les avis clients."""
    return (fact.filter("is_paid").groupBy("product_id")
            .agg(F.sum("quantity").alias("units"), F.sum("line_total_cents").alias("revenue_cents"))
            .join(products.select("product_id", "name", "brand", "category", "avg_review_rating", "n_reviews"),
                  "product_id")
            .orderBy(F.desc("revenue_cents")).limit(n))


def fill_history(fill: DataFrame) -> DataFrame:
    """Une ligne par entrepôt et par heure : l'historique du remplissage (tendance pour la logistique)."""
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return fill.select("warehouse_id", "warehouse", "units", "capacity_units", "fill_rate", "is_alert",
                       F.lit(hour).cast("timestamp").alias("hour"))


def delivery_lead_times(deliveries: DataFrame) -> DataFrame:
    """Par jour de livraison : combien de commandes livrées, et les délais moyens (en heures) de préparation et de livraison."""
    return (deliveries.filter(F.col("delivered_at").isNotNull())
            .groupBy(F.to_date("delivered_at").alias("delivered_date"))
            .agg(F.count("*").alias("orders_delivered"),
                 F.round(F.avg("hours_to_prepare"), 2).alias("avg_hours_to_prepare"),
                 F.round(F.avg("hours_to_deliver"), 2).alias("avg_hours_to_deliver"))
            .orderBy("delivered_date"))


def run(spark: SparkSession) -> dict:
    fact, products, fill = cur(spark, "fact_order_lines"), cur(spark, "dim_product"), cur(spark, "warehouse_fill")
    c = {"sales_by_day_category": storage.overwrite(sales_by_day_category(fact), config.path("consumption", "sales_by_day_category")),
         "sales_by_skin_type": storage.overwrite(sales_by_skin_type(fact), config.path("consumption", "sales_by_skin_type")),
         "top_products": storage.overwrite(top_products(fact, products), config.path("consumption", "top_products")),
         "warehouse_fill_rate": storage.overwrite(fill, config.path("consumption", "warehouse_fill_rate"))}
    # MERGE : relancer dans la même heure met à jour la ligne de l'heure au lieu d'en ajouter une
    c["warehouse_fill_history"] = storage.merge(fill_history(fill), config.path("consumption", "warehouse_fill_history"),
                                                ["warehouse_id", "hour"])
    if storage.exists(spark, config.path("curated", "fact_deliveries")):
        c["delivery_lead_times"] = storage.overwrite(delivery_lead_times(cur(spark, "fact_deliveries")),
                                                     config.path("consumption", "delivery_lead_times"))
    alerts = [r.asDict() for r in fill.filter("is_alert").collect()]
    return {"counts": c, "fill": [r.asDict() for r in fill.collect()], "alerts": alerts}
