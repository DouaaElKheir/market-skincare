"""
Import du catalogue Skincare Sephora (Kaggle) dans MongoDB, collection market.catalog
Usage : python db/mongo/import_catalog.py data/product_info.csv
Modèle aligné sur Market.pptx (slide 5) : product_id entier unique, prix en centimes,
status active/inactive, attributes variables selon le produit.
"""
import ast, math, os, sys
from datetime import datetime, timezone
import pandas as pd
from pymongo import ASCENDING, MongoClient, TEXT, UpdateOne


def clean(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v


def build_documents(csv_path):
    df = pd.read_csv(csv_path)
    df = df[df["primary_category"] == "Skincare"].sort_values("product_id").reset_index(drop=True)
    docs, now = [], datetime.now(timezone.utc)
    for i, r in df.iterrows():
        highlights = clean(r["highlights"])
        tags = ast.literal_eval(highlights) if highlights else []
        attributes = {
            "size": clean(r["size"]),
            "variation_type": clean(r["variation_type"]),
            "variation_value": clean(r["variation_value"]),
            "ingredients": clean(r["ingredients"]),
            "subcategory": clean(r["tertiary_category"]),
            "rating": clean(r["rating"]),
            "reviews": int(r["reviews"]) if clean(r["reviews"]) is not None else None,
            "loves_count": int(r["loves_count"]),
            "sephora_exclusive": bool(r["sephora_exclusive"]),
            "online_only": bool(r["online_only"]),
            "limited_edition": bool(r["limited_edition"]),
            "new": bool(r["new"]),
        }
        attributes = {k: v for k, v in attributes.items() if v is not None}
        docs.append({
            "product_id": i + 1,
            "sephora_id": r["product_id"],
            "name": r["product_name"],
            "brand": r["brand_name"],
            "category": r["secondary_category"],
            "price_cents": int(round(float(r["price_usd"]) * 100)),
            "status": "active",
            "tags": tags,
            "description": (f"{r['brand_name']} — {r['product_name']}. " + ", ".join(tags)).strip(),
            "attributes": attributes,
            "indexed_at": now,
        })
    return docs


def main():
    csv_path = sys.argv[1] if len(sys.argv) > 1 else "data/product_info.csv"
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))["market"]
    docs = build_documents(csv_path)
    ops = [UpdateOne({"product_id": d["product_id"]}, {"$set": d}, upsert=True) for d in docs]
    res = db.catalog.bulk_write(ops)
    db.catalog.create_index([("product_id", ASCENDING)], unique=True, name="uniq_product_id")
    db.catalog.create_index([("category", ASCENDING)], name="idx_category")
    db.catalog.create_index([("name", TEXT), ("description", TEXT)], name="txt_name_description")
    db.counters.update_one({"_id": "product_id"}, {"$set": {"seq": len(docs)}}, upsert=True)
    print(f"{len(docs)} produits traités — insérés : {res.upserted_count}, mis à jour : {res.modified_count}")
    print(f"Documents dans market.catalog : {db.catalog.count_documents({})}")


if __name__ == "__main__":
    main()
