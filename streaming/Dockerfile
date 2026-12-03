# Spark 4 a besoin de Java 17 ; image Debian « bookworm » où Java 17 est disponible
FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*
ENV TZ=UTC PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Télécharge le connecteur Kafka de Spark UNE fois, pendant la construction (démarrage plus rapide ensuite)
RUN python -c "from pyspark.sql import SparkSession; \
SparkSession.builder.config('spark.jars.packages','org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.1') \
.config('spark.jars.ivy','/opt/ivy').getOrCreate().stop()"
COPY app ./app
EXPOSE 9108 4040
CMD ["python", "-m", "app.main"]
