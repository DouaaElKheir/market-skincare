"""
Données FIGÉES pour l'évaluation : chaque outil renvoie toujours la même chose.
Ainsi, seule la qualité du modèle varie d'un passage à l'autre (et on sait exactement quels chiffres sont vrais).
Le scénario : un incident sur le service Stock en pleine journée de soldes.
"""
from app import tools
from app.tools import ToolError

PRODUCTS = {
    104: "Mini Brightening Dark Spot Vitamin C Serum", 231: "Vitamin Eye Masks",
    187: "The Nightly Retinol + Peptide Anti-Aging Serum", 205: "Solution Skin-Perfecting Daily Chemical Exfoliator",
    318: "Hydrating Rose Toner", 77: "Classic Face Sunscreen SPF 50 White Tea", 412: "Honey Butter Beeswax Lip Balm",
}
STOCK = {104: (2, 2, 10), 231: (0, 0, 10), 187: (1, 1, 10), 205: (1, 0, 10), 318: (4, 0, 10), 77: (6, 0, 10), 412: (6, 0, 10)}


def kpis(ctx, args):
    return {"aujourdhui": {"orders_total": 312, "orders_paid": 287, "orders_failed": 14, "orders_cancelled": 11,
                           "revenue_cents": 1854320, "avg_basket_cents": 6461, "freshness_seconds": 4.2,
                           "revenue_eur": 18543.2, "avg_basket_eur": 64.61},
            "parcours_15_min": {"views": 1840, "add_to_cart": 312, "checkouts": 120, "abandoned_carts": 9}}


def alerts(ctx, args):
    rows = [
        {"type": "STOCK_LOW", "severite": "high", "message": "Stock bas : produit 104 (0 disponible)",
         "heure": "2026-12-15T14:02:10Z", "delai_detection_s": 1.8},
        {"type": "PAYMENT_FAILURE_SPIKE", "severite": "high", "message": "14 paiements refusés en 5 minutes",
         "heure": "2026-12-15T13:58:40Z", "delai_detection_s": 2.6},
        {"type": "ORDER_PEAK", "severite": "medium", "message": "Pic : 46 commandes en 30 secondes",
         "heure": "2026-12-15T13:41:00Z", "delai_detection_s": 1.1},
    ]
    if args.get("type"):
        rows = [a for a in rows if a["type"] == args["type"]]
    return {"alertes": rows}


ORDERS = {"PAID": 15, "PREPARING": 6, "PAYMENT_FAILED": 3, "CANCELLED": 1}


def orders(ctx, args):
    st = args.get("status")
    counts = {st: ORDERS.get(st, 0)} if st else dict(ORDERS)
    last = [{"id": 5031 - i, "statut": s, "total_eur": round(42.5 + 7 * i, 2), "date": f"2026-12-15T14:{50 - i:02d}:00Z"}
            for i, s in enumerate(["PAID", "PREPARING", "PAYMENT_FAILED", "PAID", "CANCELLED", "PAID"]) if not st or s == st]
    return {"nombre": sum(counts.values()), "par_statut": counts, "dernieres": last}


def low_stock(ctx, args):
    rows = sorted(STOCK.items(), key=lambda kv: kv[1][0] - kv[1][1])
    return {"produits": [{"produit": PRODUCTS[p], "product_id": p, "disponible": q - r, "seuil": s} for p, (q, r, s) in rows]}


def warehouses(ctx, args):
    return {"entrepots": [{"nom": "Paris-Nord", "remplissage_pct": 93.4, "statut": "saturation_proche"},
                          {"nom": "Lyon", "remplissage_pct": 71.2, "statut": "normal"},
                          {"nom": "Marseille", "remplissage_pct": 58.0, "statut": "normal"}]}


def health(ctx, args):
    ok = lambda s: {"service": s, "en_bonne_sante": True, "p95_ms": 38, "erreurs_5xx_pct": 0.0}
    return {"services": [ok("analytics"), ok("auth"), ok("catalog"),
                         {"service": "inventory", "en_bonne_sante": False, "p95_ms": 2140, "erreurs_5xx_pct": 38.5},
                         {"service": "orders", "en_bonne_sante": True, "p95_ms": 1850, "erreurs_5xx_pct": 12.0},
                         ok("payments")],
            "disjoncteurs_ouverts": ["inventory"], "pannes_simulees_mode_chaos": []}


def forecast(ctx, args):
    rows = [(104, 0, 1.85, 0.0, "CRITIQUE"), (231, 0, 0.92, 0.0, "CRITIQUE"), (187, 0, 0.61, 0.0, "CRITIQUE"),
            (205, 1, 0.42, 2.4, "CRITIQUE"), (318, 4, 0.9, 4.4, "ELEVE"), (77, 6, 1.1, 5.5, "ELEVE")]
    return {"nombre_par_risque": {"CRITIQUE": 13, "ELEVE": 6, "MOYEN": 28, "OK": 140},
            "plus_menaces": [{"produit": PRODUCTS[p], "product_id": p, "disponible": d, "ventes_par_jour": v,
                              "jours_avant_rupture": j, "risque": r} for p, d, v, j, r in rows],
            "methode": "moyenne des ventes sur 28 jours, les jours récents comptent plus (demi-vie 7 jours)"}


def restock(ctx, args):
    try:
        pid = int(args.get("product_id"))
    except (TypeError, ValueError):
        raise ToolError("product_id manquant ou invalide")
    if pid not in STOCK:
        raise ToolError("le service a répondu 404")
    q, r, s = STOCK[pid]
    add = int(args.get("quantity") or 0) or max(3 * s - (q - r), 10)
    add = max(1, min(add, 1000))
    return {"proposition": {"type": "restock", "product_id": pid, "produit": PRODUCTS[pid], "stock_actuel": q,
                            "disponible": q - r, "seuil": s, "ajout": add, "nouveau_stock": q + add},
            "note": "Proposition seulement : rien n'est modifié tant que l'utilisateur n'a pas cliqué sur Confirmer."}


FIXTURES = {"get_kpis": kpis, "get_alerts": alerts, "get_orders": orders, "get_low_stock": low_stock,
            "get_warehouses": warehouses, "get_service_health": health, "get_stockout_forecast": forecast,
            "propose_restock": restock}


def install():
    """Remplace le code des outils par les données figées (le contrôle des rôles de run_tool est conservé)."""
    for name, fn in FIXTURES.items():
        tools.BY_NAME[name].run = fn


def outputs(used):
    """Ce que le modèle a réellement lu : on rejoue chaque appel (déterministe) pour vérifier ses chiffres."""
    out = []
    for u in used:
        fn = FIXTURES.get(u["name"])
        if fn and u.get("ok"):
            try:
                out.append(fn(None, u.get("args") or {}))
            except ToolError:
                pass
    return out
