"""Réglages du job Spark, lus dans l'environnement."""
import os
import time

# Tout le traitement se fait en UTC : sinon Python convertirait les heures des fenêtres dans le fuseau
# de la machine (ex. Paris = UTC+1) et les fenêtres seraient décalées d'une heure dans la base.
os.environ["TZ"] = "UTC"
time.tzset()

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
SOURCE = os.getenv("STREAM_SOURCE", "kafka")              # "kafka" en vrai ; "files" pour les tests
FILES_DIR = os.getenv("STREAM_FILES_DIR", "/tmp/stream-in")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://analytics_svc:changeme@postgres:5432/market")
CHECKPOINT_DIR = os.getenv("CHECKPOINT_DIR", "/checkpoints")   # point de sauvegarde : reprise après panne

WINDOW = os.getenv("WINDOW", "30 seconds")                 # taille des fenêtres de calcul
ORDERS_WATERMARK = os.getenv("ORDERS_WATERMARK", "1 minute")    # retard maximum accepté pour une commande
CLICKS_WATERMARK = os.getenv("CLICKS_WATERMARK", "30 seconds")  # retard maximum accepté pour un clic
SESSION_GAP = os.getenv("SESSION_GAP", "2 minutes")        # inactivité qui termine une visite (30 min en vrai)
TRIGGER = os.getenv("TRIGGER", "5 seconds")                # Spark traite un micro-lot toutes les 5 s

PEAK_ORDERS = int(os.getenv("PEAK_ORDERS_PER_WINDOW", "20"))           # pic : plus de 20 commandes en 30 s
FAILURE_SPIKE_RATIO = float(os.getenv("FAILURE_SPIKE_RATIO", "0.4"))   # « fraude » : > 40 % de paiements refusés
FAILURE_SPIKE_MIN = int(os.getenv("FAILURE_SPIKE_MIN_ORDERS", "10"))   # ... sur au moins 10 commandes
HIGH_VALUE_CART = int(os.getenv("HIGH_VALUE_CART_CENTS", "10000"))     # panier abandonné > 100 € -> alerte
METRICS_PORT = int(os.getenv("METRICS_PORT", "9108"))

# Connecteur Kafka pour Spark (même version que PySpark ; téléchargé une fois, à la construction de l'image)
SPARK_KAFKA_PACKAGE = "org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.1"
IVY_DIR = os.getenv("IVY_DIR", "/opt/ivy")
