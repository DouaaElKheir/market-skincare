"""
Simulateur de navigation sur le site Market Skincare : envoie des clics dans le topic Kafka « clicks ».

Chaque visite (session) suit un parcours réaliste :
  1. le client regarde 1 à 5 produits                       -> action « view »
  2. dans 50 % des cas il en ajoute au panier               -> « add_to_cart »
  3. 60 % des paniers vont jusqu'au paiement                -> « checkout »
     les 40 % restants sont des PANIERS ABANDONNÉS (détectés plus tard par Spark)
Environ 5 % des clics arrivent EN RETARD (horodatés 20 s dans le passé) : c'est ce que gère le watermark.
"""
import logging
import os
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

from events import EventPublisher

EVENTS_PER_SECOND = float(os.getenv("EVENTS_PER_SECOND", "5"))
LATE_RATIO = float(os.getenv("LATE_RATIO", "0.05"))
PRODUCTS = int(os.getenv("PRODUCT_COUNT", "2420"))
CUSTOMERS = int(os.getenv("CUSTOMER_COUNT", "500"))

log = logging.getLogger("simulator")


def session_clicks(rng=random):
    """Renvoie la liste des clics (dictionnaires) d'une visite."""
    session = f"s-{uuid.uuid4().hex[:8]}"
    customer = rng.randint(1, CUSTOMERS)
    viewed = [rng.randint(1, PRODUCTS) for _ in range(rng.randint(1, 5))]
    clicks = [{"session_id": session, "customer_id": customer, "product_id": p, "action": "view",
               "cart_value_cents": 0} for p in viewed]
    if rng.random() < 0.5:
        cart = rng.sample(viewed, k=rng.randint(1, len(viewed)))
        value = 0
        for p in cart:
            value += rng.randint(1500, 9000)
            clicks.append({"session_id": session, "customer_id": customer, "product_id": p,
                           "action": "add_to_cart", "cart_value_cents": value})
        if rng.random() < 0.6:
            clicks.append({"session_id": session, "customer_id": customer, "product_id": None,
                           "action": "checkout", "cart_value_cents": value})
    return clicks


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [simulator] %(message)s")
    publisher = EventPublisher("simulator")
    log.info("simulateur démarré : %.1f clics/s, %.0f %% de clics en retard", EVENTS_PER_SECOND, LATE_RATIO * 100)
    sent = 0
    while True:
        for click in session_clicks():
            when = datetime.now(timezone.utc)
            if random.random() < LATE_RATIO:
                # Un clic « en retard » : il s'est produit il y a 20 s mais n'arrive que maintenant (réseau mobile lent...)
                when -= timedelta(seconds=20)
            publisher.publish("clicks", key=click["session_id"], event_type="click", payload=click, event_time=when)
            sent += 1
            if sent % 500 == 0:
                log.info("%d clics envoyés", sent)
            time.sleep(1 / EVENTS_PER_SECOND)


if __name__ == "__main__":
    main()
