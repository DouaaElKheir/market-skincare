"""Structure des événements Kafka (copie des contrats contracts/events/*.schema.json)."""
from pyspark.sql.types import (ArrayType, IntegerType, LongType, StringType, StructField, StructType,
                               TimestampType)

ENVELOPE = [
    StructField("event_id", StringType()),
    StructField("event_type", StringType()),
    StructField("event_time", TimestampType()),
    StructField("source", StringType()),
    StructField("version", IntegerType()),
]

ORDER = StructType(ENVELOPE + [
    StructField("order_id", LongType()),
    StructField("customer_id", LongType()),
    StructField("status", StringType()),
    StructField("total_cents", LongType()),
    StructField("items", ArrayType(StructType([
        StructField("product_id", LongType()),
        StructField("quantity", IntegerType()),
        StructField("unit_price_cents", LongType()),
    ]))),
])

STOCK = StructType(ENVELOPE + [
    StructField("change", StringType()),
    StructField("order_id", LongType()),
    StructField("product_id", LongType()),
    StructField("warehouse_id", IntegerType()),
    StructField("quantity", IntegerType()),
    StructField("reserved", IntegerType()),
    StructField("available", IntegerType()),
    StructField("reorder_level", IntegerType()),
])

CLICK = StructType(ENVELOPE + [
    StructField("session_id", StringType()),
    StructField("customer_id", LongType()),
    StructField("product_id", LongType()),
    StructField("action", StringType()),
    StructField("cart_value_cents", LongType()),
])
