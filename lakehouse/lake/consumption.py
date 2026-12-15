"""Zone CONSUMPTION : les indicateurs prêts à afficher, calculés à partir de curated.

Seule zone lisible par le compte consommateur (tableaux de bord, analystes).
"""
from datetime import date, datetime, timezone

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


def stockout_forecast(fact: DataFrame, stock: DataFrame, window_days: int = None, half_life_days: float = None) -> DataFrame:
    """Dans combien de jours chaque produit sera-t-il en rupture ?

    Méthode (volontairement simple et expliquable) :
      1. rythme de vente par jour = moyenne des ventes payées des `window_days` derniers jours,
         où une vente compte 2 fois moins toutes les `half_life_days` journées (moyenne mobile exponentielle) ;
      2. jours restants = stock disponible (quantité - réservé) ÷ rythme ;
      3. risque : CRITIQUE / ELEVE / MOYEN selon les seuils de config, OK au-delà, SANS_VENTE si aucune vente récente.
    La fenêtre est ancrée sur la dernière commande connue (et non sur « aujourd'hui ») : un week-end sans
    commande ne fait pas fondre le rythme de vente.
    """
    window_days = window_days or config.FORECAST_WINDOW_DAYS
    half_life_days = half_life_days or config.FORECAST_HALF_LIFE_DAYS
    paid = fact.filter("is_paid")
    anchor = paid.agg(F.max("order_date")).first()[0] or date.today()
    age = F.datediff(F.lit(anchor), F.col("order_date"))
    weight = F.pow(F.lit(0.5), age / F.lit(float(half_life_days)))
    total_weight = sum(0.5 ** (a / half_life_days) for a in range(window_days))     # poids des 28 jours, ventes ou non
    rates = (paid.withColumn("_age", age).filter((F.col("_age") >= 0) & (F.col("_age") < window_days))
             .groupBy("product_id")
             .agg((F.sum(F.col("quantity") * weight) / F.lit(total_weight)).alias("daily_rate")))
    available = F.greatest(F.col("quantity") - F.col("reserved"), F.lit(0))
    base = (stock.select("product_id", "warehouse_id", available.alias("available"))
            .join(rates, "product_id", "left").fillna({"daily_rate": 0.0}))
    days_left = F.when(F.col("daily_rate") > 0, F.round(F.col("available") / F.col("daily_rate"), 1))
    out = (base.withColumn("days_left", days_left)
           .withColumn("risk", F.when(F.col("days_left").isNull(), "SANS_VENTE")
                                .when(F.col("days_left") <= config.RISK_CRITICAL_DAYS, "CRITIQUE")
                                .when(F.col("days_left") <= config.RISK_HIGH_DAYS, "ELEVE")
                                .when(F.col("days_left") <= config.RISK_MEDIUM_DAYS, "MOYEN")
                                .otherwise("OK"))
           .withColumn("stockout_date", F.date_add(F.lit(anchor), F.ceil("days_left").cast("int")))
           .withColumn("daily_rate", F.round("daily_rate", 4))
           .withColumn("as_of", F.lit(anchor)))
    return out.select("product_id", "warehouse_id", "available", "daily_rate", "days_left", "stockout_date", "risk", "as_of")


RISKS = ["CRITIQUE", "ELEVE", "MOYEN", "OK", "SANS_VENTE"]


def run(spark: SparkSession) -> dict:
    fact, products, fill = cur(spark, "fact_order_lines"), cur(spark, "dim_product"), cur(spark, "warehouse_fill")
    c = {"sales_by_day_category": storage.overwrite(sales_by_day_category(fact), config.path("consumption", "sales_by_day_category")),
         "sales_by_skin_type": storage.overwrite(sales_by_skin_type(fact), config.path("consumption", "sales_by_skin_type")),
         "top_products": storage.overwrite(top_products(fact, products), config.path("consumption", "top_products")),
         "warehouse_fill_rate": storage.overwrite(fill, config.path("consumption", "warehouse_fill_rate"))}
    # MERGE : relancer dans la même heure met à jour la ligne de l'heure au lieu d'en ajouter une
    c["warehouse_fill_history"] = storage.merge(fill_history(fill), config.path("consumption", "warehouse_fill_history"),
                                                ["warehouse_id", "hour"])
    forecast = stockout_forecast(fact, cur(spark, "stock_current"))
    c["stockout_forecast"] = storage.overwrite(forecast, config.path("consumption", "stockout_forecast"))
    counts = {r["risk"]: r["n"] for r in forecast.groupBy("risk").agg(F.count("*").alias("n")).collect()}
    top = [r.asDict() for r in forecast.filter(F.col("risk").isin("CRITIQUE", "ELEVE"))
           .orderBy("days_left", F.desc("daily_rate")).limit(config.FORECAST_TOP_N).collect()]
    if storage.exists(spark, config.path("curated", "fact_deliveries")):
        c["delivery_lead_times"] = storage.overwrite(delivery_lead_times(cur(spark, "fact_deliveries")),
                                                     config.path("consumption", "delivery_lead_times"))
    alerts = [r.asDict() for r in fill.filter("is_alert").collect()]
    return {"counts": c, "fill": [r.asDict() for r in fill.collect()], "alerts": alerts,
            "forecast": {"counts": {k: counts.get(k, 0) for k in RISKS}, "top": top}}
