# Une seule image pour tous les traitements du lac (batch, streaming, démo) : Spark 4 + Delta Lake + accès S3
FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*
ENV TZ=UTC PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Télécharge UNE fois, pendant la construction, les jars Delta, S3 (hadoop-aws + SDK AWS) et Kafka
RUN python -c "from pyspark.sql import SparkSession; \
SparkSession.builder.config('spark.jars.packages', \
'io.delta:delta-spark_2.13:4.0.1,org.apache.hadoop:hadoop-aws:3.4.1,org.apache.spark:spark-sql-kafka-0-10_2.13:4.0.1') \
.config('spark.jars.ivy','/opt/ivy').getOrCreate().stop()"
COPY lake ./lake
EXPOSE 4040
CMD ["python", "-m", "lake.inspect_lake"]
