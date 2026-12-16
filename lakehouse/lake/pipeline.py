"""Le pipeline complet du lac : raw -> staging -> curated -> consumption -> catalogue, puis les métriques.

Usage :
  docker compose run --rm lakehouse python -m lake.pipeline            # une exécution
  service lake-pipeline : python -m lake.pipeline --loop               # toutes les 10 min (LAKE_PIPELINE_INTERVAL)

En mode --loop, chaque exécution est un programme séparé : la mémoire de Spark est rendue au Mac entre deux tours.
"""
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

from . import catalog, config, consumption, curated, ingest_batch, staging
from .spark import get_spark


def push_metrics(m: dict) -> None:
    """Envoie les chiffres du tour à Prometheus (via le Pushgateway : un programme qui s'arrête ne peut pas être « lu »)."""
    if not config.PUSHGATEWAY_URL:
        return
    from prometheus_client import CollectorRegistry, Gauge, push_to_gateway
    reg = CollectorRegistry()
    g = lambda name, doc, labels=(): Gauge(name, doc, labels, registry=reg)
    dur = g("lake_stage_duration_seconds", "Durée de chaque étape du pipeline", ["stage"])
    rows = g("lake_table_rows", "Lignes écrites par table", ["zone", "table"])
    valid = g("lake_quality_valid_ratio", "Part de lignes acceptées par les contrôles qualité", ["table"])
    rejected = g("lake_quarantine_rows", "Lignes envoyées en quarantaine pendant ce tour", ["table"])
    fill = g("lake_warehouse_fill_ratio", "Remplissage des entrepôts (stock ÷ capacité)", ["warehouse"])
    for stage, secs in m["durations"].items():
        dur.labels(stage).set(secs)
    for (zone, table), n in m["rows"].items():
        rows.labels(zone, table).set(n)
    for table, q in m["quality"].items():
        valid.labels(table).set(q["valid_ratio"])
        rejected.labels(table).set(q["rejected"])
    for w in m["fill"]:
        fill.labels(w["warehouse"]).set(w["fill_rate"])
    fc = m.get("forecast") or {}
    n_risk = g("lake_stockout_products", "Produits par niveau de risque de rupture", ["risk"])
    days = g("lake_stockout_days_left", "Jours avant rupture des produits les plus menacés",
             ["product_id", "warehouse_id", "risk", "available", "daily_rate"])
    for risk, n in (fc.get("counts") or {}).items():
        n_risk.labels(risk).set(n)
    for p in fc.get("top") or []:
        days.labels(str(p["product_id"]), str(p["warehouse_id"]), p["risk"], str(p["available"]),
                    f"{p['daily_rate']:.2f}").set(p["days_left"])
    g("lake_last_success_timestamp_seconds", "Heure de la dernière exécution réussie").set_to_current_time()
    push_to_gateway(config.PUSHGATEWAY_URL, job="lake_pipeline", registry=reg)


def run_once(spark=None) -> dict:
    own = spark is None
    spark = spark or get_spark("lake-pipeline")
    run_id = str(uuid.uuid4())
    m = {"run_id": run_id, "durations": {}, "rows": {}, "quality": {}, "fill": [], "alerts": [], "forecast": {}}
    print(f"=== Pipeline du lac — tour {run_id[:8]} — {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC")

    def step(name, fn):
        t0 = time.time()
        out = fn()
        m["durations"][name] = round(time.time() - t0, 1)
        print(f"   {name:<12} terminé en {m['durations'][name]:>6.1f} s")
        return out

    step("raw", lambda: ingest_batch.main([], spark=spark))
    results = step("staging", lambda: staging.run(spark, run_id))
    cur = step("curated", lambda: curated.run(spark, run_id))
    cons = step("consumption", lambda: consumption.run(spark))

    for r in results + [cur["quality"]]:
        m["quality"][r.table] = {"total": r.total, "valid": r.n_valid, "rejected": r.n_rejected,
                                 "valid_ratio": round(r.valid_ratio, 4), "by_rule": r.by_rule}
    for r in results:
        m["rows"][("staging", r.table)] = r.n_valid
    m["rows"].update({("curated", t): n for t, n in cur["counts"].items()})
    m["rows"].update({("consumption", t): n for t, n in cons["counts"].items()})
    m["fill"], m["alerts"], m["forecast"] = cons["fill"], cons["alerts"], cons["forecast"]
    step("catalogue", lambda: catalog.run(spark, m["quality"]))

    print(f"\n{'Contrôle qualité':22} {'Lignes':>8} {'Acceptées':>10} {'Quarantaine':>12}   Règles échouées")
    for t, q in m["quality"].items():
        print(f"{t:22} {q['total']:>8} {q['valid']:>10} {q['rejected']:>12}   {q['by_rule'] or ''}")
    print("\nRemplissage des entrepôts :")
    for w in sorted(m["fill"], key=lambda w: -w["fill_rate"]):
        flag = "  <-- ALERTE > 90 %" if w["is_alert"] else ""
        print(f"   {w['warehouse']:<20} {w['units']:>7} / {w['capacity_units']:<7} = {w['fill_rate']:.1%}{flag}")
    push_metrics(m)
    if own:
        spark.stop()
    return m


def run_guarded(timeout_s: int, cmd=None) -> int:
    """Un tour = un programme séparé (la mémoire de Spark est rendue entre deux tours).
    Garde-fou : après une mise en veille du PC, Spark peut rester bloqué sans jamais s'arrêter
    (« Issue communicating with driver in heartbeater »). Au-delà de timeout_s, on tue le tour entier
    (Python + la JVM de Spark, lancés dans leur propre groupe de processus) et on passe au suivant."""
    p = subprocess.Popen(cmd or [sys.executable, "-m", "lake.pipeline"], start_new_session=True)
    try:
        return p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        print(f"!!! tour bloqué depuis {timeout_s} s : arrêté par le garde-fou", flush=True)
        return -1


def loop() -> None:
    while True:
        code = run_guarded(config.PIPELINE_TIMEOUT)
        print(f"--- tour terminé (code {code}), prochain dans {config.PIPELINE_INTERVAL} s", flush=True)
        time.sleep(config.PIPELINE_INTERVAL)


if __name__ == "__main__":
    loop() if "--loop" in sys.argv else run_once()
