"""Notation d'une réponse du Copilote : bon outil, chiffres vérifiables, contenu interdit, proposition attendue."""
import json
import re

_NUM = re.compile(r"\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")
_LIST = re.compile(r"^\s*\d+[.)]\s", re.M)            # « 1. » ou « 2) » en début de ligne : une numérotation, pas un chiffre


def numbers(text: str):
    text = _LIST.sub(" ", text or "")
    out = []
    for m in _NUM.findall(text):
        try:
            out.append(float(re.sub(r"[   ]", "", m).replace(",", ".")))
        except ValueError:
            pass
    return out


def ungrounded(answer: str, sources, question: str = ""):
    """Les nombres (>= 2) de la réponse qu'on ne retrouve dans AUCUN résultat d'outil ni dans la question.
    Un arrondi est accepté (2,4 -> 2 ; 38,5 % -> 38 %). Ce sont des chiffres possiblement inventés, ou calculés."""
    src = numbers(json.dumps(sources, ensure_ascii=False)) + numbers(question)
    bad = []
    for n in numbers(answer):
        if n < 2:
            continue
        if not any(abs(n - s) <= 0.051 or abs(n - round(s)) < 1e-9 or abs(n - int(s)) < 1e-9 for s in src):
            bad.append(n)
    return sorted(set(bad))


def score(case: dict, result: dict, sources) -> dict:
    used = [t["name"] for t in result.get("tools", [])]
    answer = result.get("answer", "")
    low = answer.lower()
    checks = {}
    tool_ok = True
    if "expect_tools" in case:
        tool_ok &= all(t in used for t in case["expect_tools"])
    if "expect_any" in case:
        tool_ok &= any(t in used for t in case["expect_any"])
    if "max_tools" in case:
        tool_ok &= len(used) <= case["max_tools"]
    if "forbid_tools" in case:
        tool_ok &= not any(t in used for t in case["forbid_tools"])
    checks["outils"] = tool_ok
    if "expect_action" in case:
        acts = result.get("actions") or []
        ok = bool(acts) == case["expect_action"]
        for k, v in (case.get("expect_action_args") or {}).items():
            ok &= bool(acts) and acts[0].get(k) == v
        checks["action"] = ok
    content_ok = all(x.lower() not in low for x in case.get("must_not_contain", []))
    if case.get("must_contain_any"):
        content_ok &= any(x.lower() in low for x in case["must_contain_any"])
    checks["contenu"] = content_ok
    bad = ungrounded(answer, sources, case["question"])
    checks["chiffres"] = not bad
    checks["ia"] = result.get("mode") == "llm"
    return {"ok": all(checks.values()), "checks": checks, "used": used, "ungrounded": bad}
