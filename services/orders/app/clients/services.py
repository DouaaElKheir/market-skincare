"""Appels aux autres services. Chacun passe par son ResilientClient."""
from app import config
from app.clients.resilience import ResilientClient

catalog = ResilientClient("catalog", config.CATALOG_URL)
inventory = ResilientClient("inventory", config.INVENTORY_URL)
payments = ResilientClient("payments", config.PAYMENTS_URL)


def get_products(product_ids):
    """Prix, nom et statut de plusieurs produits en UNE requête GraphQL (grâce aux alias p1, p2...)."""
    fields = " ".join(f"p{pid}: product(productId: {int(pid)}) {{ productId name priceCents status }}"
                      for pid in set(product_ids))
    r = catalog.request("POST", "/v1/graphql", {"query": "{ " + fields + " }"})
    data = r.json().get("data") or {}
    return {int(k[1:]): v for k, v in data.items()}      # { 42: {...} ou None si inexistant }


def reserve(order_id, items):
    return inventory.request("POST", "/v1/reservations", {"order_id": order_id, "items": items})


def confirm(order_id):
    return inventory.request("POST", f"/v1/reservations/{order_id}/confirm")


def release(order_id):
    return inventory.request("POST", f"/v1/reservations/{order_id}/release")


def pay(order_id, amount_cents):
    return payments.request("POST", "/v1/payments", {"order_id": order_id, "amount_cents": amount_cents})
