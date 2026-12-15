"""Diagnostic du modèle de langage, à lancer DANS le conteneur du Copilote (ne montre jamais la clé) :
   Get-Content scripts/diag_llm.py | docker exec -i market-copilot python -"""
import os

import httpx

key = os.environ.get("GEMINI_API_KEY", "")
model = os.environ.get("LLM_MODEL", "gemini-flash-latest")
print("clé présente :", bool(key), "· longueur :", len(key), "· modèle :", model)
base = "https://generativelanguage.googleapis.com/v1beta"
msg = {"model": model, "messages": [{"role": "user", "content": "Réponds juste : ok"}]}


def essai(nom, fn):
    try:
        r = fn()
        print(f"{nom:34} -> {r.status_code} {r.text[:160].strip()!r}")
    except Exception as e:
        print(f"{nom:34} -> ERREUR {type(e).__name__} : {e}")


essai("openai + Bearer", lambda: httpx.post(base + "/openai/chat/completions", json=msg, timeout=30,
                                            headers={"Authorization": "Bearer " + key}))
essai("openai + x-goog-api-key", lambda: httpx.post(base + "/openai/chat/completions", json=msg, timeout=30,
                                                    headers={"x-goog-api-key": key}))
essai("natif generateContent", lambda: httpx.post(f"{base}/models/{model}:generateContent", timeout=30,
                                                   headers={"x-goog-api-key": key},
                                                   json={"contents": [{"parts": [{"text": "Réponds juste : ok"}]}]}))
essai("openai + Bearer (HTTP/1.1 sans keepalive)", lambda: httpx.Client(timeout=30, limits=httpx.Limits(max_keepalive_connections=0)).post(
    base + "/openai/chat/completions", json=msg, headers={"Authorization": "Bearer " + key, "Connection": "close"}))
