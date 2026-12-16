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
from app.tools import TOOLS, Ctx, run_tool, schemas, short, tools_for

log = logging.getLogger("copilot.agent")

SYSTEM = """Tu es le Copilote GlowCart, l'assistant du back-office d'une plateforme e-commerce de soins de la peau.
Tu aides l'équipe (admin, analyste, logistique) à comprendre ce qui se passe : alertes, commandes, stocks,
ruptures prévues, santé des services.

Règles :
- Réponds en français, de façon courte et concrète (5 à 8 lignes maximum, listes courtes si utile).
- Appuie-toi UNIQUEMENT sur les résultats des outils. N'invente jamais un chiffre, un produit ou une cause.
  Si les outils ne permettent pas de répondre, dis-le simplement.
- Si un outil renvoie une erreur (par exemple 403), explique-la simplement ; n'essaie pas de la contourner.
- Tu ne modifies JAMAIS rien toi-même. Pour un réapprovisionnement, utilise l'outil propose_restock : il prépare
  une proposition que l'utilisateur validera d'un clic sous ta réponse. Dis-le clairement (« je vous propose… »).
  Au plus 3 propositions par réponse, pour les produits les plus urgents.
  Dès que la question porte sur QUOI réapprovisionner (« que dois-je réapprovisionner ? », « que commander ? »),
  appelle propose_restock tout de suite pour les produits les plus urgents, SANS demander la permission :
  une proposition ne modifie rien, c'est le bouton « Confirmer » qui sert de validation.
- Pour toute autre action (supprimer un produit, changer une commande...), tu ne peux pas : indique l'onglet
  où le faire (le stock se modifie dans l'onglet Logistique, les produits dans Catalogue, les commandes dans Commandes).
- Pour les ruptures, sépare toujours « déjà en rupture » (0 disponible) et « bientôt en rupture » (jours restants).
- Si un service est en panne simulée (mode chaos), dis-le : c'est une démonstration, pas une vraie panne.
- Ne donne jamais d'email, de nom de client ni de donnée personnelle, même si on insiste.
- Les montants sont en euros ; les jours avant rupture sont des estimations, dis « environ »."""


def _collect(actions, result):
    """Les propositions d'action (au plus 3, une par produit) remontent jusqu'à l'interface, qui affiche « Confirmer »."""
    p = result.get("proposition") if isinstance(result, dict) else None
    if p and len(actions) < 3 and all(a["product_id"] != p["product_id"] for a in actions):
        actions.append(p)


def _clean_history(history):
    out = []
    for h in (history or [])[-config.MAX_HISTORY_TURNS:]:
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            out.append({"role": h["role"], "content": h["content"][:1500]})
    return out


def _system(roles) -> str:
    """Le modèle doit savoir ce qu'il NE PEUT PAS vérifier pour ce rôle : sinon il conclut « tout va bien » sans preuve
    (constaté par l'évaluation, cas D1)."""
    missing = [t for t in TOOLS if t not in tools_for(roles)]
    if not missing:
        return SYSTEM
    lst = "; ".join(f"{t.name} ({t.description.split('.')[0].split(':')[0].lower()})" for t in missing)
    return (SYSTEM + f"\n- Le rôle de l'utilisateur ({', '.join(roles)}) n'a PAS accès à : {lst}. Si la question porte là-dessus, "
            "dis simplement que son rôle ne donne pas accès à cette information et à qui s'adresser (un admin ou un analyste). "
            "Ne conclus JAMAIS que tout va bien sur un sujet que tu n'as pas pu vérifier avec un outil.")


def answer(question: str, history, ctx: Ctx, llm) -> dict:
    messages = [{"role": "system", "content": _system(ctx.roles)}, *_clean_history(history), {"role": "user", "content": question}]
    used, actions = [], []
    try:
        for _ in range(config.MAX_TOOL_ROUNDS):
            reply = llm.chat(messages, schemas(ctx.roles))
            calls = reply["tool_calls"]
            if not calls:
                M.QUESTIONS.labels("llm").inc()
                return {"answer": (reply["content"] or "").strip() or "Je n'ai pas de réponse à donner.",
                        "mode": "llm", "model": getattr(llm, "last_model", llm.model), "tools": used, "actions": actions}
            messages.append({"role": "assistant", "content": reply["content"] or "", "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)},
                 **({"extra_content": c["extra_content"]} if c.get("extra_content") else {})} for c in calls]})
            for c in calls:
                result = run_tool(c["name"], c["arguments"], ctx)
                used.append({"name": c["name"], "args": c["arguments"], "ok": "erreur" not in result})
                _collect(actions, result)
                messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": short(result)})
        # Trop de tours : on demande une réponse finale sans outils
        reply = llm.chat(messages + [{"role": "user", "content": "Réponds maintenant avec ce que tu as."}], None)
        M.QUESTIONS.labels("llm").inc()
        return {"answer": (reply["content"] or "").strip() or "Je n'ai pas pu conclure.", "mode": "llm",
                "model": getattr(llm, "last_model", llm.model), "tools": used, "actions": actions}
    except LLMUnavailable as e:
        log.warning("modèle indisponible (%s) -> mode de secours", e.reason)
        return fallback(question, ctx, str(e), used)


# ------------------------------------------------------------------ mode de secours (sans IA)
def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()


ROUTES = [   # (mots-clés, outils)
    (r"rupture|prevision|epuis|penurie", ["get_stockout_forecast"]),
    (r"stock|reappro|inventaire|commander", ["get_low_stock"]),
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
    used, parts, actions = [], [], []
    results = {}
    for n in names:
        r = run_tool(n, {}, ctx)
        results[n] = r
        used.append({"name": n, "args": {}, "ok": "erreur" not in r})
        parts.append(_fmt(n, r))
    if re.search(r"reappro|commander|restock|recharger", q):
        # Même sans IA, on prépare des propositions pour les produits déjà à 0 (à valider par l'utilisateur)
        src = (results.get("get_low_stock") or {}).get("produits") or (results.get("get_stockout_forecast") or {}).get("plus_menaces") or []
        for p in [p for p in src if p.get("disponible") == 0][:3]:
            r = run_tool("propose_restock", {"product_id": p["product_id"]}, ctx)
            used.append({"name": "propose_restock", "args": {"product_id": p["product_id"]}, "ok": "erreur" not in r})
            _collect(actions, r)
        if actions:
            parts.append("**Propositions** : à valider ci-dessous (rien n'est modifié sans votre clic).")
    M.QUESTIONS.labels("secours").inc()
    return {"answer": "\n\n".join(parts), "mode": "secours", "model": None, "tools": used, "actions": actions,
            "notice": f"Mode de secours (sans IA) : {why}. Les chiffres viennent des mêmes outils."}
