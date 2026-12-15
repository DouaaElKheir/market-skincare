"""
Les outils du Copilote : 7 fonctions en LECTURE SEULE. Aucune ne crée, modifie ou supprime quoi que ce soit.

Deux garde-fous :
  1. Chaque outil appelle les API avec le JETON DE L'UTILISATEUR connecté (pas un jeton « super-admin »).
     Les services appliquent donc leur propre RBAC : si l'utilisateur n'a pas le droit, l'outil reçoit un 403.
  2. Seuls des chiffres agrégés partent vers le modèle de langage : jamais d'email ni de nom de client.
"""
import json
import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List

import httpx

from app import config, observability_metrics as M

log = logging.getLogger("copilot.tools")

ANY = ("admin", "analyst", "logistics")
OPS = ("admin", "analyst")                      # même règle que l'onglet Observabilité


@dataclass
class Ctx:
    """Qui pose la question : son jeton est transmis tel quel aux services."""
    token: str
    user: str
    roles: List[str] = field(default_factory=list)


class ToolError(Exception):
    pass


def _get(base: str, path: str, ctx: Ctx, params=None):
    try:
        r = httpx.get(base + path, params=params, headers={"Authorization": f"Bearer {ctx.token}"},
                      timeout=config.TOOL_TIMEOUT_S)
    except httpx.HTTPError as e:
        raise ToolError(f"service injoignable ({type(e).__name__})")
    if r.status_code == 403:
        raise ToolError("403 : votre rôle n'a pas le droit de lire cette information")
    if r.status_code >= 400:
        raise ToolError(f"le service a répondu {r.status_code}")
    return r.json()


def _prom(query: str):
    """Prometheus n'a pas de jeton : le contrôle de rôle est fait par l'outil (OPS / ANY)."""
    try:
        r = httpx.get(config.PROMETHEUS_URL + "/api/v1/query", params={"query": query}, timeout=config.TOOL_TIMEOUT_S)
        r.raise_for_status()
        return r.json()["data"]["result"]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise ToolError(f"Prometheus injoignable ({type(e).__name__})")


def _names(ids, ctx: Ctx) -> Dict[int, str]:
    """Noms des produits (catalogue, GraphQL) ; à défaut « Produit #id »."""
    ids = list(dict.fromkeys(int(i) for i in ids))[:30]
    out = {i: f"Produit #{i}" for i in ids}
    if not ids:
        return out
    q = "query { " + " ".join(f"p{i}: product(productId: {i}) {{ name }}" for i in ids) + " }"
    try:
        r = httpx.post(config.CATALOG_URL + "/v1/graphql", json={"query": q},
                       headers={"Authorization": f"Bearer {ctx.token}"}, timeout=config.TOOL_TIMEOUT_S)
        data = (r.json() or {}).get("data") or {}
        for i in ids:
            if data.get(f"p{i}"):
                out[i] = data[f"p{i}"]["name"]
    except Exception:
        pass
    return out


def _limit(args, default=10, high=20) -> int:
    try:
        return max(1, min(int(args.get("limit", default)), high))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ les outils
def get_kpis(ctx, args):
    summary = _get(config.ANALYTICS_URL, "/v1/dashboard/summary", ctx)
    funnel = _get(config.ANALYTICS_URL, "/v1/dashboard/funnel", ctx)
    return {"aujourdhui": {**summary, "revenue_eur": round(summary["revenue_cents"] / 100, 2),
                           "avg_basket_eur": round(summary["avg_basket_cents"] / 100, 2)},
            "parcours_15_min": funnel}


def get_alerts(ctx, args):
    params = {"limit": _limit(args)}
    if args.get("type") in ("STOCK_LOW", "ORDER_PEAK", "PAYMENT_FAILURE_SPIKE", "ABANDONED_CART"):
        params["type"] = args["type"]
    rows = _get(config.ANALYTICS_URL, "/v1/alerts", ctx, params)
    return {"alertes": [{"type": a["type"], "severite": a["severity"], "message": a["message"],
                         "heure": a["event_time"], "delai_detection_s": a["detection_delay_seconds"]} for a in rows]}


def get_orders(ctx, args):
    params = {"limit": _limit(args, 20, 100)}
    if args.get("status") in ("PENDING", "PAID", "PREPARING", "PAYMENT_FAILED", "DELIVERED", "CANCELLED"):
        params["status"] = args["status"]
    rows = _get(config.ORDERS_URL, "/v1/orders", ctx, params)
    par_statut: Dict[str, int] = {}
    for o in rows:
        par_statut[o["status"]] = par_statut.get(o["status"], 0) + 1
    # Pas de nom de client : on ne garde que l'identifiant, le statut, le montant et la date
    return {"nombre": len(rows), "par_statut": par_statut,
            "dernieres": [{"id": o["id"], "statut": o["status"], "total_eur": round(o["total_cents"] / 100, 2),
                           "date": o["created_at"]} for o in rows[:8]]}


def get_low_stock(ctx, args):
    rows = _get(config.INVENTORY_URL, "/v1/inventory/low-stock", ctx, {"limit": _limit(args)})
    names = _names([s["product_id"] for s in rows], ctx)
    return {"produits": [{"produit": names[s["product_id"]], "product_id": s["product_id"],
                          "disponible": s["available"], "seuil": s["reorder_level"]} for s in rows]}


def get_warehouses(ctx, args):
    rows = _get(config.INVENTORY_URL, "/v1/warehouses", ctx)
    return {"entrepots": [{"nom": w["name"], "remplissage_pct": w["fill_rate"], "statut": w["status"]} for w in rows]}


def get_service_health(ctx, args):
    healthy = {r["metric"].get("service"): r["value"][1] for r in _prom("service_healthy")}
    p95 = {r["metric"].get("service"): r["value"][1] for r in _prom(
        "histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[5m])))")}
    err = {r["metric"].get("service"): r["value"][1] for r in _prom(
        '100 * sum by (service) (rate(http_requests_total{status=~"5.."}[5m])) / sum by (service) (rate(http_requests_total[5m]))')}

    def num(v, nd=3):
        try:
            f = float(v)
            return None if f != f else round(f, nd)       # « NaN » (aucune requête récente) -> null
        except (TypeError, ValueError):
            return None
    return {"services": [{"service": s, "en_bonne_sante": healthy[s] == "1", "p95_ms": None if num(p95.get(s)) is None else round(num(p95.get(s)) * 1000),
                          "erreurs_5xx_pct": num(err.get(s), 2)} for s in sorted(healthy)]}


def get_stockout_forecast(ctx, args):
    counts = {r["metric"]["risk"]: int(float(r["value"][1])) for r in _prom("lake_stockout_products")}
    rows = _prom("lake_stockout_days_left")
    items = sorted(rows, key=lambda r: (float(r["value"][1]), -float(r["metric"].get("daily_rate", 0))))[:_limit(args)]
    names = _names([r["metric"]["product_id"] for r in items], ctx)
    return {"nombre_par_risque": counts,
            "plus_menaces": [{"produit": names[int(r["metric"]["product_id"])], "product_id": int(r["metric"]["product_id"]),
                              "disponible": int(r["metric"]["available"]), "ventes_par_jour": float(r["metric"]["daily_rate"]),
                              "jours_avant_rupture": float(r["value"][1]), "risque": r["metric"]["risk"]} for r in items],
            "methode": "moyenne des ventes sur 28 jours, les jours récents comptent plus (demi-vie 7 jours)"}


# ------------------------------------------------------------------ le catalogue d'outils
@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    roles: tuple
    run: Callable


def _p(**props):
    return {"type": "object", "properties": props, "additionalProperties": False}


TOOLS: List[Tool] = [
    Tool("get_kpis", "Chiffres du jour : commandes, chiffre d'affaires, panier moyen, fraîcheur des données, et parcours visiteurs des 15 dernières minutes.",
         _p(), ANY, get_kpis),
    Tool("get_alerts", "Dernières alertes temps réel (stock bas, pic de commandes, paiements en échec, paniers abandonnés).",
         _p(type={"type": "string", "enum": ["STOCK_LOW", "ORDER_PEAK", "PAYMENT_FAILURE_SPIKE", "ABANDONED_CART"]},
            limit={"type": "integer", "description": "1 à 20"}), ANY, get_alerts),
    Tool("get_orders", "Commandes récentes (sans données personnelles) avec répartition par statut.",
         _p(status={"type": "string", "enum": ["PENDING", "PAID", "PREPARING", "PAYMENT_FAILED", "DELIVERED", "CANCELLED"]},
            limit={"type": "integer", "description": "1 à 100"}), ANY, get_orders),
    Tool("get_low_stock", "Produits dont le stock disponible est sous le seuil de réapprovisionnement.",
         _p(limit={"type": "integer", "description": "1 à 20"}), ANY, get_low_stock),
    Tool("get_warehouses", "Taux de remplissage des entrepôts (alerte au-dessus de 90 %).", _p(), ANY, get_warehouses),
    Tool("get_service_health", "Santé des microservices : état, latence p95 et taux d'erreurs 5xx sur 5 minutes (Prometheus).",
         _p(), OPS, get_service_health),
    Tool("get_stockout_forecast", "Prévision de rupture de stock : produits qui seront en rupture le plus tôt, avec les jours restants.",
         _p(limit={"type": "integer", "description": "1 à 20"}), ANY, get_stockout_forecast),
]
BY_NAME = {t.name: t for t in TOOLS}


def tools_for(roles) -> List[Tool]:
    """Les outils que CET utilisateur a le droit d'utiliser : le modèle ne voit pas les autres."""
    return [t for t in TOOLS if set(roles) & set(t.roles)]


def schemas(roles) -> List[dict]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in tools_for(roles)]


def run_tool(name: str, args: dict, ctx: Ctx) -> dict:
    """Exécute un outil et ne lève jamais : une erreur devient {"erreur": "..."} que le modèle sait expliquer."""
    tool = BY_NAME.get(name)
    if tool is None:
        M.TOOL_CALLS.labels(name="inconnu", status="refuse").inc()
        return {"erreur": f"outil inconnu : {name}"}
    if not set(ctx.roles) & set(tool.roles):
        log.warning("outil refusé : utilisateur=%s roles=%s outil=%s", ctx.user, ctx.roles, name)
        M.TOOL_CALLS.labels(name=name, status="refuse").inc()
        return {"erreur": "403 : votre rôle n'a pas le droit d'utiliser cet outil"}
    try:
        out = tool.run(ctx, args if isinstance(args, dict) else {})
        M.TOOL_CALLS.labels(name=name, status="ok").inc()
        log.info("outil=%s utilisateur=%s ok", name, ctx.user)
        return out
    except ToolError as e:
        M.TOOL_CALLS.labels(name=name, status="erreur").inc()
        return {"erreur": str(e)}
    except Exception as e:                                   # un bug dans un outil ne doit pas casser le chat
        log.exception("outil %s a planté", name)
        M.TOOL_CALLS.labels(name=name, status="erreur").inc()
        return {"erreur": f"erreur interne de l'outil ({type(e).__name__})"}


def short(result: dict, limit=6000) -> str:
    """Résultat envoyé au modèle : JSON compact, tronqué."""
    s = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return s if len(s) <= limit else s[:limit] + "…(tronqué)"
