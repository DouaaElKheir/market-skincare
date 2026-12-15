"""Diagnostic du modèle de langage, à lancer DANS le conteneur du Copilote (ne montre jamais la clé) :
   Get-Content scripts/diag_llm.py | docker exec -i market-copilot python -"""
import os

import httpx

key = os.environ.get("GEMINI_API_KEY", "")
print("clé présente :", bool(key), "· longueur :", len(key))
url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
modeles = ["gemini-flash-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-flash-lite-latest",
           "gemini-2.5-flash", "gemini-2.5-flash-lite"]
outil = [{"type": "function", "function": {"name": "get_kpis", "description": "Chiffres du jour",
                                           "parameters": {"type": "object", "properties": {}}}}]


def essai(modele, avec_outil):
    body = {"model": modele, "messages": [{"role": "user", "content": "Réponds juste : ok"}]}
    if avec_outil:
        body["tools"] = outil
    try:
        r = httpx.post(url, json=body, timeout=20, headers={"Authorization": "Bearer " + key})
        try:
            d = r.json()
            d = d[0] if isinstance(d, list) and d else d
            txt = (d.get("error") or {}).get("message") or d["choices"][0]["message"].get("content") or "(appel d'outil)"
        except Exception:
            txt = r.text
        return f"{r.status_code} {' '.join(str(txt).split())[:90]}"
    except Exception as e:
        return f"ERREUR {type(e).__name__}"


for m in modeles:
    print(f"{m:26} sans outil -> {essai(m, False)}")
    print(f"{'':26} avec outil -> {essai(m, True)}")
