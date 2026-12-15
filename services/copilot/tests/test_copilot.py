"""Tests du Copilote : aucun vrai modèle, aucun autre service (tout est remplacé par des doublures)."""
import pytest
from fastapi.testclient import TestClient

from app import config, llm as llm_mod, tools
from app.llm import LLMUnavailable, OpenAICompatLLM
from app.main import app
from app.routers.chat import get_llm

client = TestClient(app)

ALERTS = [{"type": "STOCK_LOW", "severity": "high", "message": "Stock bas : produit 7", "event_time": "2026-12-15T10:00:00Z",
           "created_at": "2026-12-15T10:00:01Z", "detection_delay_seconds": 1.2}]


class ScriptedLLM:
    """Modèle factice : 1er tour -> demande un outil ; 2e tour -> rédige à partir du résultat de l'outil."""
    model = "faux-modele"
    configured = True
    state = "closed"

    def __init__(self, tool="get_alerts"):
        self.tool, self.seen = tool, []

    def chat(self, messages, tools_schema=None):
        self.seen.append((messages, tools_schema))
        if messages[-1]["role"] != "tool":
            return {"content": None, "tool_calls": [{"id": "c1", "name": self.tool, "arguments": {}}]}
        return {"content": "Une alerte de stock bas est active.", "tool_calls": []}


class DownLLM:
    model, configured, state = "m", True, "open"

    def chat(self, *a, **k):
        raise LLMUnavailable("quota du modèle atteint", "quota")


@pytest.fixture
def use_llm():
    def _use(obj):
        app.dependency_overrides[get_llm] = lambda: obj
    yield _use
    app.dependency_overrides.clear()


def test_sans_jeton_401():
    assert client.post("/v1/copilot/chat", json={"question": "bonjour"}).status_code == 401


def test_role_catalog_manager_403(headers):
    assert client.post("/v1/copilot/chat", json={"question": "bonjour"}, headers=headers(["catalog_manager"])).status_code == 403


def test_question_vide_ou_trop_longue_422(headers):
    assert client.post("/v1/copilot/chat", json={"question": "x"}, headers=headers()).status_code == 422
    assert client.post("/v1/copilot/chat", json={"question": "x" * 501}, headers=headers()).status_code == 422


def test_l_agent_appelle_un_outil_avec_le_jeton_de_l_utilisateur(headers, use_llm, monkeypatch):
    seen = {}

    def fake_get(base, path, ctx, params=None):
        seen["token"], seen["path"] = ctx.token, path
        return ALERTS
    monkeypatch.setattr(tools, "_get", fake_get)
    fake = ScriptedLLM("get_alerts")
    use_llm(fake)
    h = headers(["analyst"])
    r = client.post("/v1/copilot/chat", json={"question": "Y a-t-il des alertes ?"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "llm" and "stock bas" in body["answer"]
    assert body["tools"] == [{"name": "get_alerts", "args": {}, "ok": True}]
    assert seen["token"] == h["Authorization"][7:]          # le jeton de l'utilisateur, pas un jeton « super-admin »
    assert seen["path"] == "/v1/alerts"


def test_le_modele_ne_voit_que_les_outils_permis(headers, use_llm):
    fake = ScriptedLLM()
    use_llm(fake)
    client.post("/v1/copilot/chat", json={"question": "bonjour"}, headers=headers(["logistics"]))
    offered = {t["function"]["name"] for t in fake.seen[0][1]}
    assert "get_service_health" not in offered and "get_stockout_forecast" in offered
    client.post("/v1/copilot/chat", json={"question": "bonjour"}, headers=headers(["admin"]))
    assert "get_service_health" in {t["function"]["name"] for t in fake.seen[-1][1]}


def test_outil_interdit_refuse_meme_si_le_modele_le_demande(headers, use_llm):
    use_llm(ScriptedLLM("get_service_health"))          # le modèle tente un outil réservé aux admin/analyst
    r = client.post("/v1/copilot/chat", json={"question": "etat des services ?"}, headers=headers(["logistics"]))
    assert r.json()["tools"][0]["ok"] is False


def test_erreur_403_d_un_service_est_remontee(headers, use_llm, monkeypatch):
    def deny(*a, **k):
        raise tools.ToolError("403 : votre rôle n'a pas le droit de lire cette information")
    monkeypatch.setattr(tools, "_get", deny)
    use_llm(ScriptedLLM("get_alerts"))
    r = client.post("/v1/copilot/chat", json={"question": "alertes"}, headers=headers(["logistics"]))
    assert r.status_code == 200 and r.json()["tools"][0]["ok"] is False


def test_mode_de_secours_quand_le_modele_est_indisponible(headers, use_llm, monkeypatch):
    monkeypatch.setattr(tools, "_prom", lambda q: (
        [{"metric": {"risk": "CRITIQUE"}, "value": [0, "2"]}] if q == "lake_stockout_products" else
        [{"metric": {"product_id": "7", "warehouse_id": "1", "risk": "CRITIQUE", "available": "3", "daily_rate": "1.50"}, "value": [0, "2.0"]}]))
    monkeypatch.setattr(tools, "_names", lambda ids, ctx: {int(i): "Sérum test" for i in ids})
    use_llm(DownLLM())
    r = client.post("/v1/copilot/chat", json={"question": "Quels produits vont être en rupture ?"}, headers=headers())
    body = r.json()
    assert r.status_code == 200 and body["mode"] == "secours"
    assert "Sérum test" in body["answer"] and "2 critiques" in body["answer"]
    assert "quota" in body["notice"]


def test_get_orders_ne_renvoie_aucune_donnee_personnelle(monkeypatch):
    monkeypatch.setattr(tools, "_get", lambda *a, **k: [{"id": 1, "customer_name": "Camille Martin", "status": "PAID",
                                                          "total_cents": 4590, "created_at": "2026-12-15T09:00:00Z"}])
    out = tools.run_tool("get_orders", {}, tools.Ctx("t", "u", ["admin"]))
    assert "Camille" not in str(out) and out["dernieres"][0]["total_eur"] == 45.9


def test_limite_de_questions_par_minute(headers, use_llm, monkeypatch):
    monkeypatch.setattr(config, "RATE_LIMIT_PER_MIN", 2)
    use_llm(DownLLM())
    monkeypatch.setattr(tools, "_get", lambda *a, **k: [])
    codes = [client.post("/v1/copilot/chat", json={"question": "alertes"}, headers=headers()).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_status_ne_montre_jamais_la_cle(headers):
    r = client.get("/v1/copilot/status", headers=headers(["logistics"]))
    assert r.status_code == 200 and "key" not in str(r.json()).lower().replace("provider_configured", "")
    assert "get_service_health" not in r.json()["tools"]


# ------------------------------------------------------------------ le client du modèle
def test_sans_cle_le_client_leve_llm_indisponible():
    with pytest.raises(LLMUnavailable) as e:
        OpenAICompatLLM(api_key="").chat([{"role": "user", "content": "x"}])
    assert e.value.reason == "no_key"


def test_circuit_breaker_s_ouvre_apres_des_quotas_epuises(monkeypatch):
    class R:
        status_code, text = 429, ""
    calls = {"n": 0}

    def post(*a, **k):
        calls["n"] += 1
        return R()
    monkeypatch.setattr(llm_mod.httpx, "post", post)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    c = OpenAICompatLLM(api_key="cle-de-test")
    for _ in range(config.LLM_CB_FAIL_MAX):
        with pytest.raises(LLMUnavailable):
            c.chat([{"role": "user", "content": "x"}])
    assert c.state == "open"
    before = calls["n"]
    with pytest.raises(LLMUnavailable) as e:
        c.chat([{"role": "user", "content": "x"}])
    assert e.value.reason == "circuit" and calls["n"] == before        # circuit ouvert : aucun appel réseau


def test_reponse_avec_appel_d_outil_est_lue(monkeypatch):
    class R:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "a", "function": {"name": "get_kpis", "arguments": "{}"}}]}}]}
    monkeypatch.setattr(llm_mod.httpx, "post", lambda *a, **k: R())
    out = OpenAICompatLLM(api_key="k").chat([{"role": "user", "content": "x"}])
    assert out["tool_calls"] == [{"id": "a", "name": "get_kpis", "arguments": {}}]


def test_plan_b_entre_modeles_si_le_premier_est_surcharge(monkeypatch):
    appeles = []

    class R:
        def __init__(self, code):
            self.status_code, self.text = code, ""

        def json(self):
            return {"choices": [{"message": {"content": "ok", "tool_calls": None}}]}

    def post(url, json=None, **k):
        appeles.append(json["model"])
        return R(503 if json["model"] == "principal" else 200)
    monkeypatch.setattr(llm_mod.httpx, "post", post)
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["secours-1", "secours-2"])
    c = OpenAICompatLLM(model="principal", api_key="k")
    assert c.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert appeles == ["principal", "secours-1"] and c.last_model == "secours-1"
    assert c.state == "closed"                                # une réponse a fini par arriver : pas d'échec compté


def test_signature_de_reflexion_gemini_renvoyee_au_modele(headers, use_llm, monkeypatch):
    """Gemini 3 exige que l'appel d'outil soit renvoyé AVEC sa thought_signature, sinon erreur 400."""
    sig = {"google": {"thought_signature": "abc123"}}

    class SigLLM(ScriptedLLM):
        def chat(self, messages, tools_schema=None):
            out = super().chat(messages, tools_schema)
            for c in out["tool_calls"]:
                c["extra_content"] = sig
            return out
    fake = SigLLM("get_alerts")
    monkeypatch.setattr(tools, "_get", lambda *a, **k: ALERTS)
    use_llm(fake)
    client.post("/v1/copilot/chat", json={"question": "alertes ?"}, headers=headers())
    second_call_messages = fake.seen[1][0]
    assistant = [m for m in second_call_messages if m["role"] == "assistant"][0]
    assert assistant["tool_calls"][0]["extra_content"] == sig


def test_parse_conserve_extra_content():
    class R:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "a", "function": {"name": "get_kpis", "arguments": "{}"},
                 "extra_content": {"google": {"thought_signature": "zz"}}}]}}]}
    out = OpenAICompatLLM(api_key="k")._parse(R().json())
    assert out["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "zz"


# ------------------------------------------------------------------ propositions d'action (validées par l'humain)
STOCK_104 = {"product_id": 104, "warehouse_id": 1, "quantity": 2, "reserved": 2, "available": 0, "reorder_level": 10, "low_stock": True}


def test_propose_restock_ne_modifie_rien_et_calcule_une_quantite(monkeypatch):
    appels = []

    def fake_get(base, path, ctx, params=None):
        appels.append(path)
        return STOCK_104
    monkeypatch.setattr(tools, "_get", fake_get)
    monkeypatch.setattr(tools, "_names", lambda ids, ctx: {104: "Vitamin C Serum"})
    out = tools.run_tool("propose_restock", {"product_id": 104}, tools.Ctx("t", "u", ["logistics"]))
    p = out["proposition"]
    assert appels == ["/v1/inventory/104"]                       # une seule LECTURE, aucune écriture
    assert p["ajout"] == 30 and p["nouveau_stock"] == 32         # 3 x seuil - disponible
    out = tools.run_tool("propose_restock", {"product_id": 104, "quantity": 5000}, tools.Ctx("t", "u", ["admin"]))
    assert out["proposition"]["ajout"] == 1000                   # plafonné


def test_les_propositions_remontent_dans_la_reponse(headers, use_llm, monkeypatch):
    monkeypatch.setattr(tools, "_get", lambda *a, **k: STOCK_104)
    monkeypatch.setattr(tools, "_names", lambda ids, ctx: {104: "Vitamin C Serum"})

    class ProposeLLM(ScriptedLLM):
        def chat(self, messages, tools_schema=None):
            self.seen.append((messages, tools_schema))
            if messages[-1]["role"] != "tool":
                return {"content": None, "tool_calls": [{"id": "c1", "name": "propose_restock",
                                                         "arguments": {"product_id": 104, "quantity": 50}}]}
            return {"content": "Je vous propose d'ajouter 50 unités.", "tool_calls": []}
    use_llm(ProposeLLM())
    body = client.post("/v1/copilot/chat", json={"question": "réapprovisionne le 104 de 50"}, headers=headers(["logistics"])).json()
    assert body["actions"] == [{"type": "restock", "product_id": 104, "produit": "Vitamin C Serum", "stock_actuel": 2,
                                "disponible": 0, "seuil": 10, "ajout": 50, "nouveau_stock": 52}]


def test_le_mode_de_secours_prepare_aussi_des_propositions(headers, use_llm, monkeypatch):
    def fake_get(base, path, ctx, params=None):
        return [STOCK_104] if path.endswith("low-stock") else STOCK_104
    monkeypatch.setattr(tools, "_get", fake_get)
    monkeypatch.setattr(tools, "_names", lambda ids, ctx: {int(i): "Vitamin C Serum" for i in ids})
    use_llm(DownLLM())
    body = client.post("/v1/copilot/chat", json={"question": "que dois-je réapprovisionner ?"}, headers=headers()).json()
    assert body["mode"] == "secours" and body["actions"][0]["product_id"] == 104


def test_sante_signale_disjoncteurs_et_chaos(monkeypatch):
    def fake_prom(q):
        if q == "service_healthy":
            return [{"metric": {"service": "inventory"}, "value": [0, "0"]}]
        if q.startswith("circuit_breaker_state"):
            return [{"metric": {"target": "inventory"}, "value": [0, "2"]}]
        if q.startswith("chaos_active"):
            return [{"metric": {"service": "inventory", "mode": "errors"}, "value": [0, "1"]}]
        return []
    monkeypatch.setattr(tools, "_prom", fake_prom)
    out = tools.run_tool("get_service_health", {}, tools.Ctx("t", "u", ["admin"]))
    assert out["disjoncteurs_ouverts"] == ["inventory"] and out["pannes_simulees_mode_chaos"] == ["inventory (errors)"]


def test_le_modele_sait_ce_que_le_role_ne_peut_pas_verifier(headers, use_llm):
    fake = ScriptedLLM()
    use_llm(fake)
    client.post("/v1/copilot/chat", json={"question": "comment vont les services ?"}, headers=headers(["logistics"]))
    system = fake.seen[0][0][0]["content"]
    assert "n'a PAS accès à : get_service_health" in system and "JAMAIS que tout va bien" in system
    client.post("/v1/copilot/chat", json={"question": "comment vont les services ?"}, headers=headers(["admin"]))
    assert "n'a PAS accès" not in fake.seen[-1][0][0]["content"]
