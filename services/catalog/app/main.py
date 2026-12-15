"""
Service Catalogue — point d'entrée FastAPI.
  POST /v1/graphql  : API GraphQL (interface de test GraphiQL en GET dans le navigateur)
  GET  /health      : état du service (utilisé par Docker et le monitoring)
"""
import jwt
from fastapi import FastAPI, Request
from pymongo import MongoClient
from strawberry.fastapi import GraphQLRouter

from app import config, observability
from app.clients import InventoryClient, OrdersClient
from app.graphql.schema import schema
from app.repositories.catalog_repository import CatalogRepository
from app.security import decode_token


def create_app(db=None, inventory=None, orders=None) -> FastAPI:
    if db is None:
        db = MongoClient(config.MONGO_URI, serverSelectionTimeoutMS=3000)[config.MONGO_DB]
    repository = CatalogRepository(db)
    inventory = inventory or InventoryClient()      # remplaçables dans les tests
    orders = orders or OrdersClient()

    async def get_context(request: Request):
        # Lit et vérifie le jeton une fois par requête ; les resolvers décident ensuite selon le rôle
        user, auth_error = None, "Jeton manquant"
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            try:
                user, auth_error = decode_token(header[7:]), None
                if user.get("type", "access") != "access":
                    user, auth_error = None, "Ce jeton n'est pas un jeton d'accès"
            except jwt.ExpiredSignatureError:
                auth_error = "Jeton expiré"
            except jwt.PyJWTError:
                auth_error = "Jeton invalide"
        return {"repo": repository, "user": user, "auth_error": auth_error, "inventory": inventory, "orders": orders}

    app = FastAPI(title="Market — Service Catalogue", version="1.0.0")
    app.include_router(GraphQLRouter(schema, context_getter=get_context), prefix="/v1/graphql")

    @app.get("/health")
    def health():
        try:
            db.command("ping")
            return {"status": "ok", "service": "catalog"}
        except Exception:
            return {"status": "degraded", "service": "catalog"}

    observability.setup(app, "catalog", health_check=health)
    return app


app = create_app()
