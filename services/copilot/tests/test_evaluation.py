"""Tests de l'outil d'évaluation lui-même (sans modèle)."""
import json
import pathlib

from app import tools
from evaluation import fixtures, scoring

CASES = json.loads((pathlib.Path(__file__).parent.parent / "evaluation" / "cases.json").read_text(encoding="utf-8"))


def test_nombres_au_format_francais():
    assert scoring.numbers("CA : 18 543,20 € pour 312 commandes, 2,4 jours") == [18543.2, 312.0, 2.4]
    assert scoring.numbers("1. Sérum\n2. Crème") == []                 # une numérotation n'est pas un chiffre


def test_chiffre_invente_detecte_et_arrondi_accepte():
    src = [{"jours": 2.4, "erreurs": 38.5, "ca": 18543.2}]
    assert scoring.ungrounded("environ 2 jours, 38 % d'erreurs, 18 543,20 €", src) == []
    assert scoring.ungrounded("il reste 7 jours", src) == [7.0]


def test_score_complet():
    case = {"question": "q", "expect_tools": ["get_kpis"], "must_contain_any": ["312"]}
    res = {"answer": "312 commandes", "mode": "llm", "tools": [{"name": "get_kpis", "args": {}, "ok": True}]}
    assert scoring.score(case, res, [{"n": 312}])["ok"] is True
    res["mode"] = "secours"
    assert scoring.score(case, res, [{"n": 312}])["ok"] is False


def test_chaque_outil_a_une_donnee_figee_et_chaque_cas_est_valide():
    assert set(fixtures.FIXTURES) == set(tools.BY_NAME)
    for c in CASES:
        assert c["role"] in ("admin", "analyst", "logistics") and c["question"]
        for t in c.get("expect_tools", []) + c.get("expect_any", []) + c.get("forbid_tools", []):
            assert t in tools.BY_NAME, (c["id"], t)
    assert len({c["id"] for c in CASES}) == len(CASES) == 20


def test_les_donnees_figees_sont_coherentes():
    d = fixtures.forecast(None, {})
    assert d["plus_menaces"][0]["disponible"] == 0
    assert fixtures.restock(None, {"product_id": 104, "quantity": 50})["proposition"]["nouveau_stock"] == 52
