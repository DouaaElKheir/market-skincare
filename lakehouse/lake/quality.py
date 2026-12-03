"""Contrôles qualité : chaque règle est une condition qui doit être VRAIE pour une ligne correcte.

Une ligne qui échoue à au moins une règle part en quarantaine, avec la liste des règles échouées.
Une valeur vide (null) fait échouer la règle : on ne laisse pas passer ce qu'on ne peut pas vérifier.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

Rule = tuple[str, Column]          # (nom de la règle, condition vraie si la ligne est correcte)


@dataclass
class QualityResult:
    table: str
    valid: DataFrame
    rejected: DataFrame
    total: int = 0
    n_valid: int = 0
    n_rejected: int = 0
    by_rule: dict = field(default_factory=dict)

    @property
    def valid_ratio(self) -> float:
        return self.n_valid / self.total if self.total else 1.0


def check(df: DataFrame, rules: list[Rule], table: str) -> QualityResult:
    failed = F.filter(
        F.array(*[F.when(~F.coalesce(cond, F.lit(False)), F.lit(name)) for name, cond in rules]),
        lambda x: x.isNotNull())
    df = df.withColumn("_errors", failed).cache()          # cache : on lit 2 fois (valides + rejetées)
    valid = df.filter(F.size("_errors") == 0).drop("_errors")
    rejected = df.filter(F.size("_errors") > 0)
    res = QualityResult(table, valid, rejected)
    res.total = df.count()
    res.n_rejected = rejected.count()
    res.n_valid = res.total - res.n_rejected
    if res.n_rejected:
        res.by_rule = {r["rule"]: r["n"] for r in
                       rejected.select(F.explode("_errors").alias("rule")).groupBy("rule").count()
                       .withColumnRenamed("count", "n").collect()}
    return res


def to_quarantine(rejected: DataFrame, table: str, run_id: str, original: Column) -> DataFrame:
    """Format commun de la quarantaine : la ligne d'origine (JSON), pourquoi elle est rejetée, quand, par quel lot."""
    now = datetime.now(timezone.utc)
    return rejected.select(
        F.lit(table).alias("table"),
        original.alias("original"),
        F.col("_errors").alias("errors"),
        F.lit(run_id).alias("run_id"),
        F.lit(now).cast("timestamp").alias("detected_at"),
        F.lit(now.date()).cast("date").alias("_run_date"))
