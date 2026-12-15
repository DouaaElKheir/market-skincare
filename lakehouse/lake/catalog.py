"""Catalogue des données : la « fiche » de chaque table du lac, régénérée à chaque exécution du pipeline.

Pour chaque table : zone, description, source, propriétaire, données personnelles ou non, colonnes et types,
nombre de lignes, version Delta et date de mise à jour, qualité (part de lignes acceptées).
Publié dans consumption/catalogue/ (catalogue.json pour les programmes, catalogue.md pour les humains).
"""
import json
from datetime import datetime, timezone

from pyspark.sql import SparkSession

from . import config, storage

# (zone, table) -> description, source, propriétaire, données personnelles
DOCS = {
    ("raw", "postgres/orders_customers"): ("Clients, copie brute (JSON)", "PostgreSQL orders.customers", "Équipe Commandes", "OUI (nom, email)"),
    ("raw", "postgres/orders_orders"): ("Commandes, copie brute (JSON)", "PostgreSQL orders.orders", "Équipe Commandes", "non"),
    ("raw", "postgres/orders_order_items"): ("Lignes de commande, copie brute", "PostgreSQL orders.order_items", "Équipe Commandes", "non"),
    ("raw", "postgres/inventory_warehouses"): ("Entrepôts, copie brute", "PostgreSQL inventory.warehouses", "Équipe Logistique", "non"),
    ("raw", "postgres/inventory_stock"): ("Stock, copie brute", "PostgreSQL inventory.stock", "Équipe Logistique", "non"),
    ("raw", "postgres/payments_payments"): ("Paiements, copie brute", "PostgreSQL payments.payments", "Équipe Paiement", "non"),
    ("raw", "mongo/catalog"): ("Catalogue produits, copie brute (JSON)", "MongoDB market.catalog", "Équipe Catalogue", "non"),
    ("raw", "files/reviews"): ("Avis clients Sephora (échantillon Kaggle)", "Fichiers CSV Kaggle", "Équipe Data", "OUI (author_id)"),
    ("raw", "kafka/events"): ("Tous les événements Kafka (commandes, stock, livraisons, clics)", "Kafka : topics orders, stock, deliveries, clicks", "Équipe Data", "non"),
    ("staging", "customers"): ("Clients typés et contrôlés ; email pseudonymisé (customer_key), nom supprimé", "raw/postgres/orders_customers", "Équipe Data", "pseudonymisé"),
    ("staging", "orders"): ("Commandes typées et contrôlées", "raw/postgres/orders_orders", "Équipe Data", "non"),
    ("staging", "order_items"): ("Lignes de commande typées et contrôlées", "raw/postgres/orders_order_items", "Équipe Data", "non"),
    ("staging", "warehouses"): ("Entrepôts typés et contrôlés", "raw/postgres/inventory_warehouses", "Équipe Data", "non"),
    ("staging", "stock"): ("Stock typé et contrôlé", "raw/postgres/inventory_stock", "Équipe Data", "non"),
    ("staging", "payments"): ("Paiements typés et contrôlés", "raw/postgres/payments_payments", "Équipe Data", "non"),
    ("staging", "catalog"): ("Produits typés et contrôlés", "raw/mongo/catalog", "Équipe Data", "non"),
    ("staging", "reviews"): ("Avis typés et contrôlés ; auteur pseudonymisé (author_key)", "raw/files/reviews", "Équipe Data", "pseudonymisé"),
    ("staging", "events_orders"): ("Événements commande, dédoublonnés par event_id", "raw/kafka/events (topic orders)", "Équipe Data", "non"),
    ("staging", "events_stock"): ("Événements stock, dédoublonnés par event_id", "raw/kafka/events (topic stock)", "Équipe Data", "non"),
    ("staging", "events_deliveries"): ("Événements de livraison (préparée, livrée), dédoublonnés par event_id", "raw/kafka/events (topic deliveries)", "Équipe Logistique", "non"),
    ("staging", "events_clicks"): ("Clics, dédoublonnés par event_id", "raw/kafka/events (topic clicks)", "Équipe Data", "non"),
    ("curated", "dim_product"): ("Produit + note moyenne des avis", "staging catalog + reviews", "Équipe Data", "non"),
    ("curated", "dim_customer"): ("Client pseudonymisé : code, type de peau, ville", "staging customers", "Équipe Data", "pseudonymisé"),
    ("curated", "fact_order_lines"): ("Une ligne par produit commandé, avec commande, client et produit", "staging orders + order_items + customers + catalog", "Équipe Data", "non"),
    ("curated", "stock_current"): ("Stock actuel : photo de la base + événements Kafka plus récents", "staging stock + events_stock", "Équipe Data", "non"),
    ("curated", "warehouse_fill"): ("Remplissage actuel de chaque entrepôt", "curated stock_current + staging warehouses", "Équipe Data", "non"),
    ("curated", "fact_deliveries"): ("Une ligne par commande suivie : heures de préparation et de livraison, délais", "staging events_deliveries + orders", "Équipe Logistique", "non"),
    ("consumption", "sales_by_day_category"): ("Ventes payées par jour et par catégorie", "curated fact_order_lines", "Équipe Data", "non"),
    ("consumption", "sales_by_skin_type"): ("Ventes par type de peau et catégorie", "curated fact_order_lines", "Équipe Data", "non"),
    ("consumption", "top_products"): ("Les 20 produits qui rapportent le plus, avec leur note", "curated fact_order_lines + dim_product", "Équipe Data", "non"),
    ("consumption", "warehouse_fill_rate"): ("Remplissage des entrepôts, alerte au-dessus de 90 %", "curated warehouse_fill", "Équipe Logistique", "non"),
    ("consumption", "delivery_lead_times"): ("Délais moyens de préparation et de livraison par jour", "curated fact_deliveries", "Équipe Logistique", "non"),
    ("consumption", "stockout_forecast"): ("Prévision de rupture : rythme de vente, jours restants, date estimée et risque par produit", "curated fact_order_lines + stock_current", "Équipe Logistique", "non"),
    ("consumption", "warehouse_fill_history"): ("Historique horaire du remplissage", "curated warehouse_fill", "Équipe Logistique", "non"),
}


def table_info(spark: SparkSession, zone: str, table: str, quality: dict) -> dict | None:
    path = config.path(zone, *table.split("/"))
    if not storage.exists(spark, path):
        return None
    df = storage.read(spark, path)
    desc, source, owner, pii = DOCS[(zone, table)]
    info = {"zone": zone, "table": table, "path": path, "description": desc, "source": source, "owner": owner,
            "personal_data": pii, "rows": df.count(),
            "columns": [{"name": f.name, "type": f.dataType.simpleString()} for f in df.schema.fields
                        if not f.name.startswith("_")]}
    if config.LAKE_FORMAT == "delta":
        from delta.tables import DeltaTable
        last = DeltaTable.forPath(spark, path).history(1).collect()[0]
        info["version"], info["updated_at"] = last.version, last.timestamp.isoformat()
    q = quality.get(table)
    if q:
        info["quality"] = q
    return info


def to_markdown(entries: list[dict], generated_at: str) -> str:
    lines = ["# Catalogue des données du lac Market", "", f"Généré automatiquement le {generated_at} (UTC).", ""]
    for zone in config.ZONES:
        rows = [e for e in entries if e["zone"] == zone]
        if not rows:
            continue
        lines += [f"## Zone {zone}", "", "| Table | Description | Lignes | Données personnelles | Qualité | Source |",
                  "|---|---|---|---|---|---|"]
        for e in rows:
            q = e.get("quality")
            qtxt = f"{q['valid_ratio']:.1%} acceptées" if q else "—"
            lines.append(f"| {e['table']} | {e['description']} | {e['rows']} | {e['personal_data']} | {qtxt} | {e['source']} |")
        lines.append("")
    return "\n".join(lines)


def run(spark: SparkSession, quality: dict) -> list[dict]:
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    entries = [e for (zone, table) in DOCS if (e := table_info(spark, zone, table, quality))]
    storage.put_text("consumption/catalogue/catalogue.json",
                     json.dumps({"generated_at": generated_at, "tables": entries}, ensure_ascii=False, indent=2),
                     "application/json")
    storage.put_text("consumption/catalogue/catalogue.md", to_markdown(entries, generated_at), "text/markdown")
    return entries
