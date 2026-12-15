"""Service Copilote — l'assistant IA du back-office. Documentation interactive : /docs"""
from fastapi import FastAPI

from app import observability
from app.routers.chat import router

app = FastAPI(title="Market — Service Copilote", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "copilot"}      # le Copilote ne dépend d'aucune base : il interroge les autres services


observability.setup(app, "copilot", health_check=health)
