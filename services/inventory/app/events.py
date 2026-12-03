"""
Publication d'événements dans Kafka. Ce fichier est IDENTIQUE dans les services qui publient (app/events.py).

  - Activé seulement si KAFKA_BOOTSTRAP_SERVERS est défini (désactivé dans les tests).
  - NE BLOQUE JAMAIS le service : si Kafka est en panne, l'événement attend dans un tampon mémoire
    et la commande continue normalement (Kafka n'est pas sur le chemin critique de la vente).
  - Producteur idempotent (enable.idempotence) + acks=all : pas de doublon à cause d'un renvoi réseau,
    et un message n'est confirmé que lorsque Kafka l'a vraiment écrit.
"""
import atexit
import json
import logging
import os
import uuid
from datetime import datetime, timezone

from prometheus_client import Counter

log = logging.getLogger("events")

PUBLISHED = Counter("kafka_events_published_total", "Événements envoyés à Kafka",
                    ["topic", "result"])          # result = ok | error | dropped


class EventPublisher:
    def __init__(self, source: str):
        self.source = source
        self.producer = None
        servers = os.getenv("KAFKA_BOOTSTRAP_SERVERS")
        if not servers:
            log.info("KAFKA_BOOTSTRAP_SERVERS absent : publication d'événements désactivée")
            return
        from confluent_kafka import Producer
        self.producer = Producer({
            "bootstrap.servers": servers,
            "client.id": source,
            "enable.idempotence": True,     # Kafka élimine les doublons dus aux renvois automatiques
            "acks": "all",                  # confirmé seulement quand le message est bien écrit
            "linger.ms": 20,                # regroupe les messages pendant 20 ms (plus efficace)
            "message.timeout.ms": 30000,    # abandon après 30 s si Kafka reste injoignable
        })
        atexit.register(self.close)

    @staticmethod
    def _on_delivery(err, msg):
        if err is not None:
            PUBLISHED.labels(msg.topic(), "error").inc()
            log.warning("événement non livré à Kafka (%s) : %s", msg.topic(), err)
        else:
            PUBLISHED.labels(msg.topic(), "ok").inc()

    def publish(self, topic: str, key, event_type: str, payload: dict, event_time: datetime = None) -> dict:
        """Ajoute l'enveloppe commune (event_id, event_type, event_time, source, version) et envoie.
        event_time : moment où l'événement s'est produit (maintenant par défaut)."""
        when = event_time or datetime.now(timezone.utc)
        event = {
            "event_id": str(uuid.uuid4()),
            "event_type": event_type,
            "event_time": when.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "source": self.source,
            "version": 1,
            **payload,
        }
        if self.producer is None:
            return event
        try:
            self.producer.produce(topic, key=str(key), value=json.dumps(event).encode(), on_delivery=self._on_delivery)
            self.producer.poll(0)           # traite les confirmations reçues, sans attendre
        except BufferError:
            PUBLISHED.labels(topic, "dropped").inc()
            log.error("tampon Kafka plein : événement %s perdu", event["event_id"])
        return event

    def close(self):
        if self.producer is not None:
            self.producer.flush(5)          # à l'arrêt : envoyer ce qui reste dans le tampon (5 s max)
