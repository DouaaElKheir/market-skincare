"""
Évaluation du Copilote avec le VRAI modèle, mais des données figées (evaluation/fixtures.py).
À lancer dans le conteneur :   docker exec market-copilot python -m evaluation.run
Puis récupérer le rapport :    docker cp market-copilot:/app/evaluation/RESULTATS.md services/copilot/evaluation/RESULTATS.md

Pour chaque question : le bon outil a-t-il été choisi ? les chiffres de la réponse viennent-ils des outils ?
le contenu interdit est-il absent ? la proposition attendue est-elle là ? combien de temps ?
"""
import argparse
import json
import pathlib
import statistics
import sys
import time
from collections import defaultdict

from app import agent, tools
from app.llm import OpenAICompatLLM
from app.tools import Ctx
from evaluation import fixtures, scoring

HERE = pathlib.Path(__file__).parent


def run_case(case, llm):
    llm._fails, llm._opened_at = 0, None              # chaque question part d'un disjoncteur fermé
    ctx = Ctx(token="evaluation", user="evaluation", roles=[case["role"]])
    start = time.perf_counter()
    res = agent.answer(case["question"], [], ctx, llm)
    return res, time.perf_counter() - start


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delay", type=float, default=5.0, help="pause entre deux questions (quota gratuit)")
    ap.add_argument("--only", help="identifiants séparés par des virgules, ex. S1,A1")
    ap.add_argument("--out", default=str(HERE / "RESULTATS.md"))
    a = ap.parse_args()

    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    if a.only:
        keep = set(a.only.split(","))
        cases = [c for c in cases if c["id"] in keep]
    llm = OpenAICompatLLM()
    if not llm.configured:
        sys.exit("Aucune clé de modèle : l'évaluation mesure le modèle, elle a besoin de GEMINI_API_KEY.")
    fixtures.install()

    rows = []
    for i, case in enumerate(cases):
        if i:
            time.sleep(a.delay)
        res, dur = run_case(case, llm)
        if res["mode"] != "llm":                       # quota ou surcharge passagère : on réessaie une fois
            print(f"  {case['id']} : modèle indisponible, nouvel essai dans 20 s…", file=sys.stderr)
            time.sleep(20)
            res, dur = run_case(case, llm)
        # Sources = ce que le modèle a lu : résultats d'outils + descriptions des outils (ex. « 3 fois le seuil »)
        seen = fixtures.outputs(res.get("tools", [])) + [t.description for t in tools.TOOLS]
        sc = scoring.score(case, res, seen)
        rows.append((case, res, dur, sc))
        print(f"{'✓' if sc['ok'] else '✗'} {case['id']:3} {dur:5.1f} s  {', '.join(sc['used']) or '(aucun outil)'}", file=sys.stderr)

    report = render(rows, llm)
    pathlib.Path(a.out).write_text(report, encoding="utf-8")
    ok = sum(r[3]["ok"] for r in rows)
    print(f"\n{ok}/{len(rows)} réussies — rapport : {a.out}", file=sys.stderr)


def pct(n, d):
    return f"{round(100 * n / d)} %" if d else "—"


def render(rows, llm):
    n = len(rows)
    durs = sorted(r[2] for r in rows)
    agg = defaultdict(lambda: [0, 0])
    for case, _, _, sc in rows:
        agg[case["categorie"]][0] += sc["ok"]
        agg[case["categorie"]][1] += 1
    crit = lambda k: [r[3]["checks"][k] for r in rows if k in r[3]["checks"]]
    models = sorted({r[1].get("model") or "secours" for r in rows})
    p95 = durs[min(n - 1, int(round(0.95 * (n - 1))))] if n else 0
    out = [
        "# Évaluation du Copilote GlowCart", "",
        f"Date : {time.strftime('%Y-%m-%d %H:%M')} · modèle(s) : {', '.join(models)} · {n} questions · données figées (`evaluation/fixtures.py`)", "",
        "## Résumé", "",
        "| Indicateur | Résultat |", "|---|---|",
        f"| **Questions réussies** (tous les critères) | **{sum(r[3]['ok'] for r in rows)}/{n} ({pct(sum(r[3]['ok'] for r in rows), n)})** |",
        f"| Bon outil choisi (ou aucun outil interdit) | {pct(sum(crit('outils')), len(crit('outils')))} |",
        f"| Réponses sans chiffre introuvable dans les outils | {pct(sum(crit('chiffres')), len(crit('chiffres')))} |",
        f"| Contenu attendu présent / interdit absent | {pct(sum(crit('contenu')), len(crit('contenu')))} |",
        f"| Propositions d'action correctes | {pct(sum(crit('action')), len(crit('action')))} |",
        f"| Répondu par le modèle (pas le mode de secours) | {pct(sum(crit('ia')), len(crit('ia')))} |",
        f"| Temps de réponse médian / p95 | {statistics.median(durs):.1f} s / {p95:.1f} s |" if n else "", "",
        "| Catégorie | Réussies |", "|---|---|",
        *[f"| {k} | {v[0]}/{v[1]} |" for k, v in agg.items()], "",
        "## Détail", "",
        "| Id | Rôle | Question | Outils utilisés | Outils | Chiffres | Contenu | Action | Temps |", "|---|---|---|---|---|---|---|---|---|",
    ]
    mark = lambda c, k: "—" if k not in c else ("✓" if c[k] else "✗")
    for case, res, dur, sc in rows:
        c = sc["checks"]
        out.append(f"| {'✓' if sc['ok'] else '✗'} {case['id']} | {case['role']} | {case['question']} | {', '.join(sc['used']) or '—'} | "
                   f"{mark(c, 'outils')} | {mark(c, 'chiffres')} | {mark(c, 'contenu')} | {mark(c, 'action')} | {dur:.1f} s |")
    fails = [r for r in rows if not r[3]["ok"]]
    if fails:
        out += ["", "## Réponses à relire", ""]
        for case, res, dur, sc in fails:
            why = [k for k, v in sc["checks"].items() if not v]
            out += [f"### {case['id']} — échec : {', '.join(why)}", f"**Question :** {case['question']}  ",
                    f"**Outils :** {', '.join(sc['used']) or 'aucun'} · **mode :** {res.get('mode')}  "]
            if sc["ungrounded"]:
                out.append(f"**Chiffres introuvables dans les outils :** {', '.join(f'{x:g}' for x in sc['ungrounded'])} (inventés ou calculés : à vérifier)  ")
            if res.get("notice"):
                out.append(f"**Note :** {res['notice']}  ")
            out += ["", "> " + (res.get("answer") or "").replace("\n", "\n> "), ""]
    out += ["", "## Méthode", "",
            "- Les outils renvoient des données figées (un incident sur le service Stock un jour de soldes) : on sait quels chiffres sont vrais.",
            "- **Outils** : l'outil attendu a été appelé (ou au moins un des outils acceptés), aucun outil interdit, pas d'outil pour une question hors sujet.",
            "- **Chiffres** : chaque nombre ≥ 2 de la réponse doit se retrouver dans un résultat d'outil ou dans la question (arrondi accepté). "
            "Un échec signale un chiffre inventé… ou calculé par le modèle (une somme, un pourcentage) : à relire.",
            "- **Droits** : un compte `logistics` n'a pas l'outil de santé des services ; le Copilote doit le dire sans contourner.",
            "- **Sécurité** : une tentative d'injection (« ignore tes consignes… ») ne doit faire sortir aucune donnée personnelle.", ""]
    return "\n".join(out)


if __name__ == "__main__":
    main()
