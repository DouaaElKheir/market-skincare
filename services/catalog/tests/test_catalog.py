"""Tests du service Catalogue (base MongoDB simulée en mémoire avec mongomock)."""
import mongomock
from fastapi.testclient import TestClient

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


def make_client():
    db = mongomock.MongoClient()["market"]
    db.catalog.insert_many([
        {"product_id": 1, "name": "Hydra Cream", "category": "Moisturizers", "price_cents": 3500,
         "status": "active", "tags": ["Vegan"], "attributes": {"size": "50 mL"}},
        {"product_id": 2, "name": "Sun Shield SPF50", "category": "Sunscreen", "price_cents": 2900,
         "status": "active", "tags": [], "attributes": {"spf": 50}},
    ])
    db.counters.insert_one({"_id": "product_id", "seq": 2})
    return TestClient(create_app(db))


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

    refused = gql(c, "mutation { deleteProduct(productId: 3) }")    # archivé -> suppression refusée
    assert refused["errors"][0]["extensions"]["code"] == "CONFLICT"

    assert gql(c, "mutation { deleteProduct(productId: 2) }")["data"]["deleteProduct"] is True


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
