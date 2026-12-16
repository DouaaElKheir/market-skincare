"""Réglages du Data Lake, lus dans l'environnement (les secrets viennent du fichier .env)."""
import os
import time

# Tout en UTC, comme le job temps réel : les dates de partition ne dépendent pas du fuseau de la machine.
os.environ["TZ"] = "UTC"
time.tzset()

# --- Stockage objet (MinIO, compatible S3)
S3_ENDPOINT = os.getenv("S3_ENDPOINT", "http://minio:9000")
BUCKET = os.getenv("LAKE_BUCKET", "market-lake")
MINIO_ROOT_USER = os.getenv("MINIO_ROOT_USER", "")           # administrateur : sert UNIQUEMENT à l'initialisation
MINIO_ROOT_PASSWORD = os.getenv("MINIO_ROOT_PASSWORD", "")
LAKE_ACCESS_KEY = os.getenv("LAKE_ACCESS_KEY", "")           # compte des pipelines : lecture/écriture du lac
LAKE_SECRET_KEY = os.getenv("LAKE_SECRET_KEY", "")
LAKE_READER_KEY = os.getenv("LAKE_READER_KEY", "")           # compte des consommateurs : lecture de consumption/ seulement
LAKE_READER_SECRET = os.getenv("LAKE_READER_SECRET", "")

# --- Où et sous quel format on écrit
# En production : s3a://market-lake et le format Delta. Pour les tests : un dossier local et Parquet
# (les tests n'ont pas besoin de MinIO ni de télécharger les jars Delta).
LAKE_ROOT = os.getenv("LAKE_ROOT", f"s3a://{BUCKET}")
LAKE_FORMAT = os.getenv("LAKE_FORMAT", "delta")
ZONES = ["raw", "staging", "curated", "consumption", "quarantine"]


def path(zone: str, *parts: str) -> str:
    """Chemin d'une table du lac, ex. path('raw', 'postgres', 'orders_orders')."""
    assert zone in ZONES or zone == "_checkpoints", zone
    return "/".join([LAKE_ROOT.rstrip("/"), zone, *parts])


# --- Sources
DATABASE_URL = os.getenv("LAKE_DATABASE_URL", "postgresql://lake_reader:changeme@postgres:5432/market")
MONGO_URI = os.getenv("MONGO_URI", "mongodb://mongo:27017")
MONGO_DB = os.getenv("MONGO_DB", "market")
KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPICS = os.getenv("KAFKA_TOPICS", "orders,stock,deliveries,clicks")
KAGGLE_DIR = os.getenv("KAGGLE_DIR", "/data/kaggle")

# Tables PostgreSQL copiées dans le lac. Le schéma auth (mots de passe hachés) est volontairement exclu.
POSTGRES_TABLES = [
    "orders.customers", "orders.orders", "orders.order_items",
    "inventory.warehouses", "inventory.stock",
    "payments.payments",
]

STREAM_TRIGGER = os.getenv("LAKE_STREAM_TRIGGER", "30 seconds")   # le lac n'a pas besoin de 5 s : moins de petits fichiers
COMPACT_EVERY_S = int(os.getenv("LAKE_COMPACT_EVERY_S", "3600"))     # le flux compacte sa table (OPTIMIZE) toutes les heures

# --- Jars Spark (mêmes versions que PySpark 4.0.1 ; téléchargés une fois, à la construction de l'image)
DELTA_PACKAGE = "io.delta:delta-spark_2.13:4.0.1"            # Delta Lake 4.0.x = Spark 4.0.x
HADOOP_AWS_PACKAGE = "org.apache.hadoop:hadoop-aws:3.4.1"   # connecteur S3 (s3a://) ; Spark 4.0.1 embarque Hadoop 3.4.1
KAFKA_PACKAGE = "org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.1"
IVY_DIR = os.getenv("IVY_DIR", "/opt/ivy")

# --- Partie B : qualité, pseudonymisation, supervision
# Clé secrète de pseudonymisation (dans .env). Sans elle, impossible de retrouver un email à partir de son code.
LAKE_PSEUDO_KEY = os.getenv("LAKE_PSEUDO_KEY", "")
PUSHGATEWAY_URL = os.getenv("PUSHGATEWAY_URL", "")            # ex. pushgateway:9091 ; vide = pas de métriques
FILL_ALERT_THRESHOLD = float(os.getenv("FILL_ALERT_THRESHOLD", "0.9"))   # alerte entrepôt plein au-dessus de 90 %

# --- Prévision de rupture de stock : rythme de vente lissé (les ventes récentes comptent plus que les anciennes)
FORECAST_WINDOW_DAYS = int(os.getenv("FORECAST_WINDOW_DAYS", "28"))          # on regarde les 28 derniers jours de ventes
FORECAST_HALF_LIFE_DAYS = float(os.getenv("FORECAST_HALF_LIFE_DAYS", "7"))   # une vente vieille de 7 jours compte moitié moins
FORECAST_TOP_N = int(os.getenv("FORECAST_TOP_N", "15"))                      # produits à risque envoyés à l'interface
RISK_CRITICAL_DAYS = 3        # rupture dans 3 jours ou moins : CRITIQUE
RISK_HIGH_DAYS = 7            # dans 7 jours ou moins : ELEVE
RISK_MEDIUM_DAYS = 14         # dans 14 jours ou moins : MOYEN
PIPELINE_INTERVAL = int(os.getenv("LAKE_PIPELINE_INTERVAL", "600"))      # le pipeline tourne toutes les 10 min
PIPELINE_TIMEOUT = int(os.getenv("LAKE_PIPELINE_TIMEOUT", "2700"))     # garde-fou : un tour bloqué plus de 45 min est arrêté
