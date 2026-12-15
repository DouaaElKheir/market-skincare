"""Tests du service Catalogue (base MongoDB simulée en mémoire avec mongomock)."""
import mongomock
from fastapi.testclient import TestClient

from app.clients import ServiceUnavailable
from app.main import create_app

import time as _time

import jwt as _jwt

from app.security import JWT_SECRET


def token(*roles, sub="test"):
    now = int(_time.time())
    return _jwt.encode({"sub": sub, "roles": list(roles), "type": "access", "iat": now, "exp": now + 600},
                       JWT_SECRET, algorithm="HS256")


def auth(*roles):
    return {"Authorization": f"Bearer {token(*roles)}"}


class FakeInventory:
    """Remplace le service Stock : note les appels, peut simuler une panne."""
    def __init__(self, down=False):
        self.down, self.created, self.deleted = down, [], []

    def create_stock(self, product_id, quantity=0, warehouse_id=None):
        if self.down:
            raise ServiceUnavailable("stock")
        self.created.append((product_id, quantity, warehouse_id))

    def delete_stock(self, product_id):
        if self.down:
            raise ServiceUnavailable("stock")
        self.deleted.append(product_id)


class FakeOrders:
    """Remplace le service Commandes : counts = {product_id: nombre de lignes de commande}."""
    def __init__(self, counts=None, down=False):
        self.counts, self.down = counts or {}, down

    def product_order_count(self, product_id):
        if self.down:
            raise ServiceUnavailable("orders")
        return self.counts.get(product_id, 0)


def make_client(inventory=None, orders=None):
    db = mongomock.MongoClient()["market"]
    db.catalog.insert_many([
        {"product_id": 1, "name": "Hydra Cream", "category": "Moisturizers", "price_cents": 3500,
         "status": "active", "tags": ["Vegan"], "attributes": {"size": "50 mL"}},
        {"product_id": 2, "name": "Sun Shield SPF50", "category": "Sunscreen", "price_cents": 2900,
         "status": "active", "tags": [], "attributes": {"spf": 50}},
    ])
    db.counters.insert_one({"_id": "product_id", "seq": 2})
    client = TestClient(create_app(db, inventory=inventory or FakeInventory(), orders=orders or FakeOrders()))
    client.db = db
    return client


def gql(client, query, variables=None, headers=None):
    headers = auth("admin") if headers is None else headers
    r = client.post("/v1/graphql", json={"query": query, "variables": variables or {}}, headers=headers)
    assert r.status_code == 200
    return r.json()


def test_health():
    assert make_client().get("/health").json()["status"] == "ok"


def test_read_product_and_filter():
    c = make_client()
    d = gql(c, "{ product(productId: 1) { name priceCents attributes } }")["data"]["product"]
    assert d == {"name": "Hydra Cream", "priceCents": 3500, "attributes": {"size": "50 mL"}}
    names = [p["name"] for p in gql(c, '{ products(category: "Sunscreen") { name } }')["data"]["products"]]
    assert names == ["Sun Shield SPF50"]
    assert gql(c, "{ categories }")["data"]["categories"] == ["Moisturizers", "Sunscreen"]


def test_create_update_archive_delete():
    c = make_client()
    created = gql(c, """mutation { createProduct(input: {name: "Night Serum", category: "Treatments",
        priceCents: 4200, attributes: {ingredients: "retinol"}}) { productId status } }""")["data"]["createProduct"]
    assert created == {"productId": 3, "status": "ACTIVE"}          # compteur : 2 -> 3

    upd = gql(c, "mutation { updateProduct(productId: 3, input: {priceCents: 3900}) { priceCents name } }")
    assert upd["data"]["updateProduct"] == {"priceCents": 3900, "name": "Night Serum"}

    arch = gql(c, "mutation { archiveProduct(productId: 3) { status } }")
    assert arch["data"]["archiveProduct"]["status"] == "INACTIVE"

    # jamais commandé : même archivé, il peut être supprimé
    assert gql(c, "mutation { deleteProduct(productId: 3) }")["data"]["deleteProduct"] is True
    assert gql(c, "mutation { deleteProduct(productId: 2) }")["data"]["deleteProduct"] is True


def test_create_product_creates_its_stock():
    inv = FakeInventory()
    c = make_client(inventory=inv)
    d = gql(c, """mutation { createProduct(input: {name: "Night Serum", category: "Treatments", priceCents: 4200,
        initialStock: 25, warehouseId: 2}) { productId } }""")
    assert d["data"]["createProduct"]["productId"] == 3
    assert inv.created == [(3, 25, 2)]                       # le Stock a reçu le product_id et la quantité
    gql(c, 'mutation { createProduct(input: {name: "Other serum", category: "Treatments", priceCents: 1000}) { productId } }')
    assert inv.created[1] == (4, 0, None)                    # par défaut : stock 0, entrepôt choisi par le Stock


def test_create_product_cancelled_if_stock_down():
    c = make_client(inventory=FakeInventory(down=True))
    d = gql(c, 'mutation { createProduct(input: {name: "Night Serum", category: "Treatments", priceCents: 4200}) { productId } }')
    assert d["errors"][0]["extensions"]["code"] == "SERVICE_UNAVAILABLE"
    assert c.db.catalog.count_documents({"name": "Night Serum"}) == 0      # pas de produit « à moitié créé »


def test_negative_initial_stock_refused():
    c = make_client()
    d = gql(c, 'mutation { createProduct(input: {name: "Night Serum", category: "Treatments", priceCents: 4200, initialStock: -1}) { productId } }')
    assert d["errors"][0]["extensions"]["code"] == "BAD_USER_INPUT"


def test_delete_refused_if_already_ordered():
    inv = FakeInventory()
    c = make_client(inventory=inv, orders=FakeOrders({1: 3}))
    d = gql(c, "mutation { deleteProduct(productId: 1) }")
    assert d["errors"][0]["extensions"]["code"] == "CONFLICT"
    assert c.db.catalog.count_documents({"product_id": 1}) == 1           # le produit est toujours là
    assert inv.deleted == []                                               # et son stock aussi
    assert gql(c, "mutation { archiveProduct(productId: 1) { status } }")["data"]["archiveProduct"]["status"] == "INACTIVE"


def test_delete_removes_product_and_its_stock_if_never_ordered():
    inv = FakeInventory()
    c = make_client(inventory=inv)
    assert gql(c, "mutation { deleteProduct(productId: 2) }")["data"]["deleteProduct"] is True
    assert inv.deleted == [2]
    assert c.db.catalog.count_documents({"product_id": 2}) == 0


def test_delete_refused_if_orders_service_down():
    c = make_client(orders=FakeOrders(down=True))
    d = gql(c, "mutation { deleteProduct(productId: 2) }")
    assert d["errors"][0]["extensions"]["code"] == "SERVICE_UNAVAILABLE"
    assert c.db.catalog.count_documents({"product_id": 2}) == 1           # dans le doute, on ne supprime pas


def test_validation_errors():
    c = make_client()
    bad = gql(c, 'mutation { createProduct(input: {name: "Xyz", category: "Masks", priceCents: 0}) { productId } }')
    assert bad["errors"][0]["extensions"]["code"] == "BAD_USER_INPUT"
    missing = gql(c, "mutation { archiveProduct(productId: 999) { status } }")
    assert missing["errors"][0]["extensions"]["code"] == "NOT_FOUND"


def test_security():
    c = make_client()
    no_token = gql(c, "{ categories }", headers={})
    assert no_token["errors"][0]["extensions"]["code"] == "UNAUTHENTICATED"
    # un analyste peut lire...
    assert gql(c, "{ categories }", headers=auth("analyst"))["data"]["categories"]
    # ... mais pas modifier (contrôle dans chaque mutation)
    denied = gql(c, "mutation { archiveProduct(productId: 1) { status } }", headers=auth("analyst"))
    assert denied["errors"][0]["extensions"]["code"] == "FORBIDDEN"
    ok = gql(c, "mutation { archiveProduct(productId: 1) { status } }", headers=auth("catalog_manager"))
    assert ok["data"]["archiveProduct"]["status"] == "INACTIVE"
