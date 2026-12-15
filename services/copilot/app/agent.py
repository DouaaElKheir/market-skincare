"""
L'agent : une boucle courte « le modèle choisit un outil -> on l'exécute -> le modèle rédige la réponse ».
  - au plus MAX_TOOL_ROUNDS tours, jamais d'action d'écriture (les outils sont en lecture seule) ;
  - si le modèle est indisponible (quota, panne, pas de clé), MODE DE SECOURS : on choisit les outils par
    mots-clés et on met en forme les chiffres nous-mêmes. Le Copilote répond toujours, même sans IA.
"""
import json
import logging
import re
import unicodedata

from app import config, observability_metrics as M
from app.llm import LLMUnavailable
from app.tools import Ctx, run_tool, schemas, short

log = logging.getLogger("copilot.agent")

SYSTEM = """Tu es le Copilote GlowCart, l'assistant du back-office d'une plateforme e-commerce de soins de la peau.
Tu aides l'équipe (admin, analyste, logistique) à comprendre ce qui se passe : alertes, commandes, stocks,
ruptures prévues, santé des services.

Règles :
- Réponds en français, de façon courte et concrète (5 à 8 lignes maximum, listes courtes si utile).
- Appuie-toi UNIQUEMENT sur les résultats des outils. N'invente jamais un chiffre, un produit ou une cause.
  Si les outils ne permettent pas de répondre, dis-le simplement.
- Si un outil renvoie une erreur (par exemple 403), explique-la simplement ; n'essaie pas de la contourner.
- Tu ne peux que LIRE : tu ne modifies ni stock, ni commande, ni produit. Si on te demande d'agir, indique où
  le faire dans l'interface (onglet Logistique, Commandes, Catalogue).
- Termine par une action concrète à faire quand la situation l'exige (ex. réapprovisionner tel produit).
- Les montants sont en euros ; les jours avant rupture sont des estimations, dis « environ »."""


def _clean_history(history):
    out = []
    for h in (history or [])[-config.MAX_HISTORY_TURNS:]:
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            out.append({"role": h["role"], "content": h["content"][:1500]})
    return out


def answer(question: str, history, ctx: Ctx, llm) -> dict:
    messages = [{"role": "system", "content": SYSTEM}, *_clean_history(history), {"role": "user", "content": question}]
    used = []
    try:
        for _ in range(config.MAX_TOOL_ROUNDS):
            reply = llm.chat(messages, schemas(ctx.roles))
            calls = reply["tool_calls"]
            if not calls:
                M.QUESTIONS.labels("llm").inc()
                return {"answer": (reply["content"] or "").strip() or "Je n'ai pas de réponse à donner.",
                        "mode": "llm", "model": getattr(llm, "last_model", llm.model), "tools": used}
            messages.append({"role": "assistant", "content": reply["content"] or "", "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)},
                 **({"extra_content": c["extra_content"]} if c.get("extra_content") else {})} for c in calls]})
            for c in calls:
                result = run_tool(c["name"], c["arguments"], ctx)
                used.append({"name": c["name"], "args": c["arguments"], "ok": "erreur" not in result})
                messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": short(result)})
        # Trop de tours : on demande une réponse finale sans outils
        reply = llm.chat(messages + [{"role": "user", "content": "Réponds maintenant avec ce que tu as."}], None)
        M.QUESTIONS.labels("llm").inc()
        return {"answer": (reply["content"] or "").strip() or "Je n'ai pas pu conclure.", "mode": "llm",
                "model": getattr(llm, "last_model", llm.model), "tools": used}
    except LLMUnavailable as e:
        log.warning("modèle indisponible (%s) -> mode de secours", e.reason)
        return fallback(question, ctx, str(e), used)


# ------------------------------------------------------------------ mode de secours (sans IA)
def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()


ROUTES = [   # (mots-clés, outils)
    (r"rupture|prevision|epuis|penurie", ["get_stockout_forecast"]),
    (r"stock|reappro|inventaire", ["get_low_stock"]),
    (r"entrepot|remplissage|capacite", ["get_warehouses"]),
    (r"alerte|probleme|incident", ["get_alerts"]),
    (r"service|sante|latence|erreur|panne|lent|marche", ["get_service_health"]),
    (r"commande|livraison|livre|paiement", ["get_orders"]),
    (r"chiffre|ca\b|kpi|vente|panier|visiteur|aujourd", ["get_kpis"]),
]


def _fmt(name: str, r: dict) -> str:
    if "erreur" in r:
        return f"- {name} : {r['erreur']}"
    if name == "get_stockout_forecast":
        c = r["nombre_par_risque"]
        head = f"**Ruptures prévues** : {c.get('CRITIQUE', 0)} critiques, {c.get('ELEVE', 0)} élevées, {c.get('MOYEN', 0)} moyennes."
        rows = [f"- {p['produit']} : " + ("déjà en rupture" if p["disponible"] == 0 else
                f"{p['disponible']} en stock, ≈ {p['jours_avant_rupture']} j restants") for p in r["plus_menaces"][:5]]
        return "\n".join([head, *rows])
    if name == "get_low_stock":
        return "**Stock bas** :\n" + "\n".join(f"- {p['produit']} : {p['disponible']} dispo (seuil {p['seuil']})" for p in r["produits"][:6])
    if name == "get_warehouses":
        return "**Entrepôts** :\n" + "\n".join(f"- {w['nom']} : {w['remplissage_pct']} % ({w['statut']})" for w in r["entrepots"])
    if name == "get_alerts":
        return "**Dernières alertes** :\n" + ("\n".join(f"- [{a['severite']}] {a['message']}" for a in r["alertes"][:6]) or "- aucune")
    if name == "get_service_health":
        bad = [s for s in r["services"] if not s["en_bonne_sante"]]
        head = "**Services** : tous en bonne santé." if not bad else "**Services dégradés** : " + ", ".join(s["service"] for s in bad)
        return head + "\n" + "\n".join(f"- {s['service']} : p95 {s['p95_ms']} ms, erreurs {s['erreurs_5xx_pct']} %" for s in r["services"] if s["p95_ms"] is not None)
    if name == "get_orders":
        return f"**Commandes récentes** ({r['nombre']}) : " + ", ".join(f"{n} {s}" for s, n in r["par_statut"].items())
    if name == "get_kpis":
        a, f = r["aujourdhui"], r["parcours_15_min"]
        return (f"**Aujourd'hui** : {a['orders_total']} commandes ({a['orders_paid']} payées), {a['revenue_eur']} € de CA, "
                f"panier moyen {a['avg_basket_eur']} €. Parcours 15 min : {f['views']} vues, {f['add_to_cart']} paniers, {f['checkouts']} paiements.")
    return json.dumps(r, ensure_ascii=False)


def fallback(question: str, ctx: Ctx, why: str, used=None) -> dict:
    q = _norm(question)
    names = []
    for pattern, tools in ROUTES:
        if re.search(pattern, q):
            names += [t for t in tools if t not in names]
    names = (names or ["get_kpis", "get_alerts"])[:3]
    used, parts = [], []
    for n in names:
        r = run_tool(n, {}, ctx)
        used.append({"name": n, "args": {}, "ok": "erreur" not in r})
        parts.append(_fmt(n, r))
    M.QUESTIONS.labels("secours").inc()
    return {"answer": "\n\n".join(parts), "mode": "secours", "model": None, "tools": used,
            "notice": f"Mode de secours (sans IA) : {why}. Les chiffres viennent des mêmes outils."}
