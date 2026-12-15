"""Démo : montrer le contenu des zones staging, curated, consumption et quarantine.

Usage : docker compose run --rm lakehouse python -m lake.show
"""
from pyspark.sql import functions as F

from . import config, storage
from .spark import get_spark


def main():
    spark = get_spark("lake-show")
    t = lambda zone, name: storage.read(spark, config.path(zone, name))

    print("=== staging/customers : l'email est devenu un code, le nom a disparu")
    t("staging", "customers").select("id", "customer_key", "skin_type", "city").show(3, truncate=24)

    print("=== quarantine : les lignes rejetées au dernier passage, et pourquoi")
    q = None
    for name in ["customers", "orders", "order_items", "stock", "catalog", "reviews", "events_orders", "events_stock",
                 "events_deliveries", "events_clicks", "fact_order_lines"]:
        p = config.path("quarantine", name)
        if storage.exists(spark, p):
            df = storage.read(spark, p)
            last = df.agg(F.max("detected_at")).first()[0]          # chaque passage ajoute ses rejets : on montre le dernier
            df = df.filter(F.col("detected_at") == last).select("table", F.explode("errors").alias("regle"))
            q = df if q is None else q.unionByName(df)
    if q is None:
        print("   (vide : aucune ligne rejetée)")
    else:
        q.groupBy("table", "regle").count().orderBy(F.desc("count")).show(truncate=False)

    print("=== consumption/top_products : les 5 produits qui rapportent le plus")
    t("consumption", "top_products").select("name", "brand", "category", "units",
                                            (F.col("revenue_cents") / 100).alias("ca_euros"),
                                            "avg_review_rating", "n_reviews").show(5, truncate=30)

    print("=== consumption/stockout_forecast : les produits qui seront en rupture le plus vite")
    t("consumption", "stockout_forecast").filter("risk in ('CRITIQUE', 'ELEVE')") \
        .orderBy("days_left").select("product_id", "available", "daily_rate", "days_left", "stockout_date", "risk").show(5)

    print("=== consumption/sales_by_skin_type : ce que chaque type de peau achète (top 2 par type)")
    from pyspark.sql import Window
    w = Window.partitionBy("skin_type").orderBy(F.desc("revenue_cents"))
    t("consumption", "sales_by_skin_type").withColumn("rang", F.row_number().over(w)).filter("rang <= 2") \
        .select("skin_type", "category", "customers", (F.col("revenue_cents") / 100).alias("ca_euros")).show(truncate=False)

    print("=== consumption/warehouse_fill_rate : remplissage des entrepôts (alerte > 90 %)")
    t("consumption", "warehouse_fill_rate").select("warehouse", "units", "capacity_units",
                                                   F.format_number(F.col("fill_rate") * 100, 1).alias("rempli_%"),
                                                   "is_alert").orderBy(F.desc("fill_rate")).show(truncate=False)
    spark.stop()


if __name__ == "__main__":
    main()
