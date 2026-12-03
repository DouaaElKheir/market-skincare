"""
La Saga « créer une commande » (orchestration).
  1. vérifier le client           (base orders)
  2. récupérer les prix           (service Catalogue)
  3. enregistrer la commande      (base orders, statut PENDING)
  4. réserver le stock            (service Stock)          -> manque de stock : CANCELLED
  5. payer                        (service Paiement)
  6a. accepté : confirmer le stock -> PAID
  6b. refusé  : rendre le stock    -> PAYMENT_FAILED        (= compensation)
Aucune transaction n'est gardée ouverte pendant un appel réseau.
"""
import logging
import uuid

from prometheus_client import Counter

from app import db
from app.clients import services
from app.clients.resilience import ServiceUnavailable
from app.events import EventPublisher
from app.repositories import orders_repository as repo

log = logging.getLogger("orders.saga")

# Métrique métier : nombre de commandes terminées par statut final (PAID, PAYMENT_FAILED, CANCELLED)
ORDERS = Counter("orders_total", "Commandes traitées par statut final", ["status"])

events = EventPublisher("orders")


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    pass


class UnavailableError(Exception):
    def __init__(self, message, order_id=None):
        super().__init__(message)
        self.order_id = order_id


def _set_status(order_id, status):
    with db.connect() as conn:
        repo.set_status(conn, order_id, status)
    ORDERS.labels(status).inc()
    log.info("commande %s -> %s", order_id, status)


def _release_quietly(order_id):
    """Compensation « au cas où » : la réservation a pu réussir côté Stock même si on n'a pas reçu la réponse.
    release est idempotent, donc l'appeler en trop est sans danger."""
    try:
        services.release(order_id)
    except ServiceUnavailable:
        log.error("impossible de rendre le stock de la commande %s : à régulariser", order_id)


def _compensate(order_id, error, finish):
    """Compensation après une panne : on rend le stock seulement si la réservation a pu être faite."""
    if error.maybe_sent:
        _release_quietly(order_id)
    finish("CANCELLED")


def create_order(customer_id, items, idempotency_key=None):
    key = idempotency_key or str(uuid.uuid4())

    # 0. Idempotence : cette demande a-t-elle déjà été traitée ?
    with db.connect() as conn:
        existing = repo.find_by_key(conn, key)
    if existing:
        return existing, True

    # 1. Le client existe-t-il ?
    with db.connect() as conn:
        if not repo.customer_exists(conn, customer_id):
            raise NotFoundError(f"Client {customer_id} introuvable")

    # Regrouper les quantités d'un même produit
    qty = {}
    for it in items:
        qty[it["product_id"]] = qty.get(it["product_id"], 0) + it["quantity"]

    # 2. Prix et statut des produits (Catalogue) — rien n'est encore écrit, donc pas de compensation si ça échoue
    try:
        products = services.get_products(qty.keys())
    except ServiceUnavailable as e:
        raise UnavailableError(str(e))
    for pid in qty:
        p = products.get(pid)
        if p is None:
            raise NotFoundError(f"Produit {pid} introuvable dans le catalogue")
        if p["status"] != "ACTIVE":
            raise ConflictError(f"Produit {pid} archivé : il ne peut plus être commandé")
    # Échouer vite : si le Stock ou le Paiement est déjà connu comme en panne (circuit ouvert),
    # inutile de créer une commande qu'on devrait annuler aussitôt.
    for client in (services.inventory, services.payments):
        if client.is_open:
            raise UnavailableError(f"{client.name} indisponible (circuit ouvert) : réessayez dans quelques secondes")

    lines = [{"product_id": pid, "quantity": q, "unit_price_cents": products[pid]["priceCents"]} for pid, q in qty.items()]

    # 3. Enregistrer la commande (PENDING) — commande + lignes dans une seule transaction
    with db.connect() as conn:
        order_id = repo.create(conn, customer_id, lines, key)
    total = sum(l["quantity"] * l["unit_price_cents"] for l in lines)
    log.info("commande %s créée (PENDING, %s centimes)", order_id, total)

    def finish(status):
        """Statut final en base + événement « order_completed » dans Kafka (topic orders, clé = client)."""
        _set_status(order_id, status)
        events.publish("orders", key=customer_id, event_type="order_completed", payload={
            "order_id": order_id, "customer_id": customer_id, "status": status,
            "total_cents": total, "items": lines})

    # 4. Réserver le stock
    try:
        r = services.reserve(order_id, [{"product_id": l["product_id"], "quantity": l["quantity"]} for l in lines])
    except ServiceUnavailable as e:
        _compensate(order_id, e, finish)
        raise UnavailableError(str(e), order_id)
    if r.status_code in (404, 409):                 # produit absent du stock ou quantité insuffisante
        finish("CANCELLED")
        return order_id, False

    # 5. Payer
    try:
        p = services.pay(order_id, total)
    except ServiceUnavailable as e:
        _release_quietly(order_id)                  # compensation : le stock, lui, a bien été réservé
        finish("CANCELLED")
        raise UnavailableError(str(e), order_id)

    # 6. Fin de la Saga
    if p.json().get("status") == "ACCEPTED":
        try:
            services.confirm(order_id)              # le stock sort réellement
        except ServiceUnavailable:
            log.error("paiement accepté mais confirmation du stock impossible pour %s : à régulariser", order_id)
        finish("PAID")
    else:
        _release_quietly(order_id)                  # compensation : paiement refusé -> stock rendu
        finish("PAYMENT_FAILED")
    return order_id, False
