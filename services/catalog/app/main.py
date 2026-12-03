"""
Service Catalogue — point d'entrée FastAPI.
  POST /v1/graphql  : API GraphQL (interface de test GraphiQL en GET dans le navigateur)
  GET  /health      : état du service (utilisé par Docker et le monitoring)
"""
from fastapi import FastAPI
from pymongo import MongoClient
from strawberry.fastapi import GraphQLRouter

from app import config
from app.graphql.schema import schema
from app.repositories.catalog_repository import CatalogRepository


def create_app(db=None) -> FastAPI:
    if db is None:
        db = MongoClient(config.MONGO_URI, serverSelectionTimeoutMS=3000)[config.MONGO_DB]
    repository = CatalogRepository(db)

    async def get_context():
        return {"repo": repository}

    app = FastAPI(title="Market — Service Catalogue", version="1.0.0")
    app.include_router(GraphQLRouter(schema, context_getter=get_context), prefix="/v1/graphql")

    @app.get("/health")
    def health():
        try:
            db.command("ping")
            return {"status": "ok", "service": "catalog"}
        except Exception:
            return {"status": "degraded", "service": "catalog"}

    return app


app = create_app()
