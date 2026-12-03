"""Tests du simulateur et du module d'événements (sans Kafka)."""
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from events import EventPublisher        # noqa: E402
from simulator import session_clicks      # noqa: E402


def test_session_is_realistic():
    rng = random.Random(1)
    for _ in range(200):
        clicks = session_clicks(rng)
        actions = [c["action"] for c in clicks]
        assert actions[0] == "view"
        assert len({c["session_id"] for c in clicks}) == 1                 # une seule session
        if "checkout" in actions:
            assert "add_to_cart" in actions and actions[-1] == "checkout"  # pas de paiement sans panier


def test_abandoned_carts_exist():
    rng = random.Random(2)
    sessions = [session_clicks(rng) for _ in range(500)]
    carts = [s for s in sessions if any(c["action"] == "add_to_cart" for c in s)]
    abandoned = [s for s in carts if not any(c["action"] == "checkout" for c in s)]
    assert 0.25 < len(abandoned) / len(carts) < 0.55                       # ~40 % de paniers abandonnés


class FakeProducer:
    def __init__(self):
        self.sent = []

    def produce(self, topic, key, value, on_delivery):
        self.sent.append((topic, key, json.loads(value)))

    def poll(self, timeout):
        return 0


def test_envelope_and_key():
    pub = EventPublisher("test")                                            # sans KAFKA_BOOTSTRAP_SERVERS
    pub.producer = FakeProducer()
    late = datetime.now(timezone.utc) - timedelta(seconds=20)
    e = pub.publish("stock", key=4, event_type="stock_changed", payload={"product_id": 7}, event_time=late)
    topic, key, value = pub.producer.sent[0]
    assert topic == "stock" and key == "4" and value == e
    assert set(e) >= {"event_id", "event_type", "event_time", "source", "version", "product_id"}
    assert e["event_time"].endswith("Z") and e["event_time"].startswith(late.strftime("%Y-%m-%dT%H:%M"))


def test_disabled_without_kafka():
    pub = EventPublisher("test")
    assert pub.producer is None
    assert pub.publish("clicks", key="s", event_type="click", payload={})["source"] == "test"
