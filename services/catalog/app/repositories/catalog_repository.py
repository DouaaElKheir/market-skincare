"""
Accès aux données MongoDB (couche repository).
C'est le SEUL endroit du service qui parle à la base : le reste du code ne connaît pas MongoDB.
"""
from datetime import datetime, timezone

from pymongo import ReturnDocument


class ProductNotFound(Exception):
    pass


class CatalogRepository:
    def __init__(self, db):
        self.catalog = db["catalog"]
        self.counters = db["counters"]

    # ---------- Lecture ----------
    def get(self, product_id: int):
        return self.catalog.find_one({"product_id": product_id}, {"_id": 0})

    def list(self, category=None, search=None, status="active", limit=20, offset=0):
        query = {}
        if status:
            query["status"] = status
        if category:
            query["category"] = category
        if search:
            query["$text"] = {"$search": search}          # utilise l'index texte (name + description)
        limit = max(1, min(limit, 100))                    # on borne la taille des réponses
        cursor = self.catalog.find(query, {"_id": 0}).sort("product_id", 1).skip(max(0, offset)).limit(limit)
        return list(cursor)

    def categories(self):
        return sorted(self.catalog.distinct("category"))

    # ---------- Écriture ----------
    def next_product_id(self) -> int:
        # $inc est atomique : deux créations simultanées ne peuvent pas obtenir le même numéro
        doc = self.counters.find_one_and_update(
            {"_id": "product_id"}, {"$inc": {"seq": 1}},
            upsert=True, return_document=ReturnDocument.AFTER,
        )
        return doc["seq"]

    def create(self, data: dict):
        doc = {
            "product_id": self.next_product_id(),
            "status": "active",
            "tags": [],
            "attributes": {},
            **{k: v for k, v in data.items() if v is not None},
            "indexed_at": datetime.now(timezone.utc),
        }
        self.catalog.insert_one(doc)
        return self.get(doc["product_id"])

    def update(self, product_id: int, changes: dict):
        changes = {k: v for k, v in changes.items() if v is not None}
        changes["indexed_at"] = datetime.now(timezone.utc)
        doc = self.catalog.find_one_and_update(
            {"product_id": product_id}, {"$set": changes},
            projection={"_id": 0}, return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            raise ProductNotFound(product_id)
        return doc

    def set_status(self, product_id: int, status: str):
        return self.update(product_id, {"status": status})

    def delete(self, product_id: int) -> bool:
        return self.catalog.delete_one({"product_id": product_id}).deleted_count == 1
