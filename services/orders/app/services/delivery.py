"""
Suivi de livraison : une commande payée passe PAID -> PREPARING -> DELIVERED.
Chaque étape est écrite en base puis publiée dans Kafka (topic « deliveries », événement « delivery_updated »),
exactement comme la Saga publie « order_completed ». Le message est envoyé APRÈS l'écriture en base.
"""
import logging

from prometheus_client import Counter

from app import db
from app.repositories import orders_repository as repo
from app.services.saga import events          # même producteur Kafka que la Saga

log = logging.getLogger("orders.delivery")

DELIVERY_STEPS = Counter("order_delivery_steps_total", "Changements de statut de livraison", ["status"])

# nouveau statut -> statut dans lequel la commande doit être pour y passer
PREVIOUS = {"PREPARING": "PAID", "DELIVERED": "PREPARING"}


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    pass


def advance(order_id, new_status, user):
    """Fait avancer la commande d'une étape. NotFoundError (404) ou ConflictError (409) sinon."""
    expected = PREVIOUS[new_status]
    with db.connect() as conn:
        order = repo.get(conn, order_id)
        if order is None:
            raise NotFoundError(f"Commande {order_id} introuvable")
        if order["status"] != expected:
            raise ConflictError(f"Commande {order_id} : statut actuel {order['status']}, "
                                f"il faut {expected} pour passer à {new_status}")
        row = repo.transition(conn, order_id, expected, new_status)
    if row is None:                       # quelqu'un a changé le statut entre la lecture et l'écriture
        raise ConflictError(f"Commande {order_id} : le statut vient de changer, rechargez la page")
    DELIVERY_STEPS.labels(new_status).inc()
    log.info("commande %s : %s -> %s (par %s)", order_id, expected, new_status, user.get("sub"))
    events.publish("deliveries", key=order_id, event_type="delivery_updated", payload={
        "order_id": order_id, "customer_id": row["customer_id"],
        "old_status": expected, "new_status": new_status, "updated_by": user.get("sub")})
