"""
Les calculs du temps réel. Fonctions « pures » : elles prennent un DataFrame et en renvoient un autre,
ce qui permet de les tester sur de petites données fixes, sans Kafka.
"""
from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from app import config


def parse(raw: DataFrame, schema) -> DataFrame:
    """Kafka donne des octets (colonne value) : on les lit comme du JSON selon le contrat.
    Les messages illisibles (champs obligatoires absents) sont écartés."""
    return (raw.select(F.from_json(F.col("value").cast("string"), schema).alias("e"))
               .select("e.*")
               .where(F.col("event_id").isNotNull() & F.col("event_time").isNotNull()))


def order_kpis(orders: DataFrame) -> DataFrame:
    """Chiffres par fenêtre de temps (30 s) : nombre de commandes par statut et chiffre d'affaires.
    Le watermark fixe le retard maximum accepté : au-delà, Spark considère la fenêtre close et oublie son état."""
    return (orders
            .withWatermark("event_time", config.ORDERS_WATERMARK)
            .groupBy(F.window("event_time", config.WINDOW).alias("w"))
            .agg(F.count("*").alias("orders_total"),
                 F.sum(F.when(F.col("status") == "PAID", 1).otherwise(0)).alias("orders_paid"),
                 F.sum(F.when(F.col("status") == "PAYMENT_FAILED", 1).otherwise(0)).alias("orders_failed"),
                 F.sum(F.when(F.col("status") == "CANCELLED", 1).otherwise(0)).alias("orders_cancelled"),
                 F.sum(F.when(F.col("status") == "PAID", F.col("total_cents")).otherwise(0)).alias("revenue_cents"))
            .select(F.col("w.start").alias("window_start"), F.col("w.end").alias("window_end"),
                    "orders_total", "orders_paid", "orders_failed", "orders_cancelled", "revenue_cents"))


def click_counts(clicks: DataFrame) -> DataFrame:
    """Navigation par fenêtre de 30 s : vues, ajouts au panier, paiements."""
    return (clicks
            .withWatermark("event_time", config.CLICKS_WATERMARK)
            .groupBy(F.window("event_time", config.WINDOW).alias("w"))
            .agg(F.sum(F.when(F.col("action") == "view", 1).otherwise(0)).alias("views"),
                 F.sum(F.when(F.col("action") == "add_to_cart", 1).otherwise(0)).alias("add_to_cart"),
                 F.sum(F.when(F.col("action") == "checkout", 1).otherwise(0)).alias("checkouts"))
            .select(F.col("w.start").alias("window_start"), F.col("w.end").alias("window_end"),
                    "views", "add_to_cart", "checkouts"))


def sessions(clicks: DataFrame) -> DataFrame:
    """Regroupe les clics par visite (fenêtre de SESSION : elle se ferme après SESSION_GAP sans clic).
    Une visite avec un panier mais sans paiement = panier abandonné."""
    return (clicks
            .withWatermark("event_time", config.CLICKS_WATERMARK)
            .groupBy(F.session_window("event_time", config.SESSION_GAP).alias("s"), "session_id", "customer_id")
            .agg(F.max(F.when(F.col("action") == "add_to_cart", 1).otherwise(0)).alias("has_cart"),
                 F.max(F.when(F.col("action") == "checkout", 1).otherwise(0)).alias("has_checkout"),
                 F.max("cart_value_cents").alias("cart_value_cents"))
            .select("session_id", "customer_id", "has_cart", "has_checkout", "cart_value_cents",
                    F.col("s.start").alias("session_start"), F.col("s.end").alias("session_end")))


def abandoned(sessions_df: DataFrame) -> DataFrame:
    return (sessions_df.where((F.col("has_cart") == 1) & (F.col("has_checkout") == 0))
            .select("session_id", "customer_id", "cart_value_cents", "session_start", "session_end"))


def stock_low_alerts(stock: DataFrame) -> DataFrame:
    """Alerte rupture proche : un mouvement laisse un stock disponible <= seuil de réapprovisionnement.
    Une seule alerte par produit et par tranche de 10 minutes (clé unique), pour ne pas inonder l'écran."""
    return (stock.where(F.col("available") <= F.col("reorder_level"))
            .select(
                F.concat_ws(":", F.lit("STOCK_LOW"), F.col("product_id"),
                            F.date_format(F.window("event_time", "10 minutes").start, "yyyyMMddHHmm")).alias("alert_key"),
                F.lit("STOCK_LOW").alias("type"),
                F.when(F.col("available") == 0, "critical").otherwise("warning").alias("severity"),
                F.format_string("Rupture de stock imminente : produit %d (entrepôt %d), %d disponible(s), seuil %d",
                                "product_id", "warehouse_id", "available", "reorder_level").alias("message"),
                F.to_json(F.struct("product_id", "warehouse_id", "available", "reorder_level")).alias("details"),
                F.col("event_time")))


def window_alerts(kpis: DataFrame) -> DataFrame:
    """Alertes calculées sur les chiffres d'une fenêtre : pic de commandes, pic de paiements refusés."""
    peak = (kpis.where(F.col("orders_total") > config.PEAK_ORDERS)
            .select(F.concat_ws(":", F.lit("ORDER_PEAK"), F.date_format("window_start", "yyyyMMddHHmmss")).alias("alert_key"),
                    F.lit("ORDER_PEAK").alias("type"), F.lit("info").alias("severity"),
                    F.format_string("Pic de commandes : %d commandes en %s", "orders_total", F.lit(config.WINDOW)).alias("message"),
                    F.to_json(F.struct("orders_total", "window_start")).alias("details"),
                    F.col("window_start").alias("event_time")))
    spike = (kpis.where((F.col("orders_total") >= config.FAILURE_SPIKE_MIN) &
                        (F.col("orders_failed") / F.col("orders_total") > config.FAILURE_SPIKE_RATIO))
             .select(F.concat_ws(":", F.lit("PAYMENT_FAILURE_SPIKE"), F.date_format("window_start", "yyyyMMddHHmmss")).alias("alert_key"),
                     F.lit("PAYMENT_FAILURE_SPIKE").alias("type"), F.lit("warning").alias("severity"),
                     F.format_string("Anomalie paiement : %d refus sur %d commandes", "orders_failed", "orders_total").alias("message"),
                     F.to_json(F.struct("orders_failed", "orders_total", "window_start")).alias("details"),
                     F.col("window_start").alias("event_time")))
    return peak.unionByName(spike)


def abandoned_alerts(abandoned_df: DataFrame) -> DataFrame:
    """Alerte pour les paniers abandonnés de forte valeur (relance commerciale)."""
    return (abandoned_df.where(F.col("cart_value_cents") >= config.HIGH_VALUE_CART)
            .select(F.concat_ws(":", F.lit("ABANDONED_CART"), F.col("session_id")).alias("alert_key"),
                    F.lit("ABANDONED_CART").alias("type"), F.lit("info").alias("severity"),
                    F.format_string("Panier abandonné à forte valeur : %.2f € (client %d)",
                                    F.col("cart_value_cents") / 100, F.col("customer_id")).alias("message"),
                    F.to_json(F.struct("session_id", "customer_id", "cart_value_cents")).alias("details"),
                    F.col("session_end").alias("event_time")))
