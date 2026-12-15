"""
Appels du Catalogue vers les autres services (Stock et Commandes), avec un jeton court du rôle service_account.
Le Catalogue ne lit jamais leurs bases : il passe par leurs API.

  - créer un produit  -> POST   /v1/inventory                  (Stock : création de la ligne de stock)
  - supprimer         -> GET    /v1/orders/by-product/{id}     (Commandes : le produit a-t-il déjà été commandé ?)
                      -> DELETE /v1/inventory/{id}             (Stock : on retire la ligne de stock)
Si un service ne répond pas, on lève ServiceUnavailable : le Catalogue refuse alors l'opération plutôt que
de laisser les bases incohérentes.
"""
import logging

import httpx

from app import config
from app.security import service_token

log = logging.getLogger("catalog.clients")


class ServiceUnavailable(Exception):
    pass


class DownstreamError(Exception):
    """Réponse inattendue d'un service (ni succès, ni erreur métier prévue)."""


def _request(method, url, json=None):
    try:
        r = httpx.request(method, url, json=json, timeout=config.HTTP_TIMEOUT_S,
                          headers={"Authorization": f"Bearer {service_token('catalog')}"})
    except httpx.TransportError as e:
        log.warning("%s %s injoignable : %s", method, url, e)
        raise ServiceUnavailable(url)
    if r.status_code >= 500:
        raise ServiceUnavailable(f"{url} a répondu {r.status_code}")
    return r


class InventoryClient:
    def __init__(self, base_url=None):
        self.base = (base_url or config.INVENTORY_URL).rstrip("/")

    def create_stock(self, product_id, quantity=0, warehouse_id=None):
        body = {"product_id": product_id, "quantity": quantity}
        if warehouse_id is not None:
            body["warehouse_id"] = warehouse_id
        r = _request("POST", f"{self.base}/v1/inventory", body)
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code == 404:
            raise DownstreamError("Entrepôt introuvable")
        raise DownstreamError(f"Stock : réponse {r.status_code}")

    def delete_stock(self, product_id):
        r = _request("DELETE", f"{self.base}/v1/inventory/{product_id}")
        if r.status_code in (204, 404):             # 404 : pas de ligne de stock, rien à retirer
            return
        raise DownstreamError(f"Stock : réponse {r.status_code}")


class OrdersClient:
    def __init__(self, base_url=None):
        self.base = (base_url or config.ORDERS_URL).rstrip("/")

    def product_order_count(self, product_id) -> int:
        r = _request("GET", f"{self.base}/v1/orders/by-product/{product_id}")
        if r.status_code == 200:
            return r.json()["order_count"]
        raise DownstreamError(f"Commandes : réponse {r.status_code}")
