"""
Schéma GraphQL (Strawberry) — implémente le contrat contracts/graphql/catalog.graphql.
Les resolvers valident les entrées puis délèguent au repository.
"""
import logging
from enum import Enum
from typing import List, Optional

import strawberry
from graphql import GraphQLError
from strawberry.scalars import JSON
from strawberry.types import Info

from app.clients import DownstreamError, ServiceUnavailable
from app.repositories.catalog_repository import ProductNotFound

log = logging.getLogger("security")


@strawberry.enum
class ProductStatus(Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


@strawberry.type
class Product:
    product_id: int
    sephora_id: Optional[str]
    name: str
    brand: Optional[str]
    category: str
    price_cents: int
    status: ProductStatus
    tags: List[str]
    description: Optional[str]
    attributes: Optional[JSON]


def to_product(doc: dict) -> Product:
    return Product(
        product_id=doc["product_id"],
        sephora_id=doc.get("sephora_id"),
        name=doc["name"],
        brand=doc.get("brand"),
        category=doc["category"],
        price_cents=doc["price_cents"],
        status=ProductStatus(doc.get("status", "active")),
        tags=doc.get("tags", []),
        description=doc.get("description"),
        attributes=doc.get("attributes"),
    )


@strawberry.input
class ProductInput:
    name: str
    category: str
    price_cents: int
    brand: Optional[str] = None
    tags: Optional[List[str]] = None
    description: Optional[str] = None
    attributes: Optional[JSON] = None
    initial_stock: int = 0                    # quantité de départ dans le service Stock (0 = produit non vendable)
    warehouse_id: Optional[int] = None        # absent : le Stock choisit l'entrepôt le moins rempli


@strawberry.input
class ProductUpdate:
    name: Optional[str] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    price_cents: Optional[int] = None
    tags: Optional[List[str]] = None
    description: Optional[str] = None
    attributes: Optional[JSON] = None


def repo(info: Info):
    return info.context["repo"]


READ_ROLES = ("admin", "catalog_manager", "analyst", "logistics", "service_account")
WRITE_ROLES = ("admin", "catalog_manager")


def require(info: Info, allowed):
    """Contrôle d'accès dans CHAQUE requête et mutation (pas seulement à l'entrée), comme demandé par le sujet.
    UNAUTHENTICATED = équivalent du 401 ; FORBIDDEN = équivalent du 403."""
    user = info.context["user"]
    if user is None:
        log.warning("UNAUTHENTICATED (%s) -> %s", info.context["auth_error"], info.field_name)
        raise GraphQLError(info.context["auth_error"], extensions={"code": "UNAUTHENTICATED"})
    if not set(user.get("roles", [])).intersection(allowed):
        log.warning("FORBIDDEN utilisateur=%s roles=%s -> %s", user["sub"], user.get("roles"), info.field_name)
        raise GraphQLError(f"Rôle insuffisant : il faut l'un de {list(allowed)}", extensions={"code": "FORBIDDEN"})
    return user


def check_price(price_cents):
    if price_cents is not None and price_cents <= 0:
        raise GraphQLError("priceCents doit être supérieur à 0", extensions={"code": "BAD_USER_INPUT"})


def not_found(product_id):
    return GraphQLError(f"Produit {product_id} introuvable", extensions={"code": "NOT_FOUND"})


@strawberry.type
class Query:
    @strawberry.field
    def product(self, info: Info, product_id: int) -> Optional[Product]:
        require(info, READ_ROLES)
        doc = repo(info).get(product_id)
        return to_product(doc) if doc else None

    @strawberry.field
    def products(self, info: Info, category: Optional[str] = None, search: Optional[str] = None,
                 status: Optional[ProductStatus] = ProductStatus.ACTIVE,
                 limit: int = 20, offset: int = 0) -> List[Product]:
        require(info, READ_ROLES)
        docs = repo(info).list(category, search, status.value if status else None, limit, offset)
        return [to_product(d) for d in docs]

    @strawberry.field
    def categories(self, info: Info) -> List[str]:
        require(info, READ_ROLES)
        return repo(info).categories()


@strawberry.type
class Mutation:
    @strawberry.mutation
    def create_product(self, info: Info, input: ProductInput) -> Product:
        require(info, WRITE_ROLES)
        check_price(input.price_cents)
        if len(input.name.strip()) < 3:
            raise GraphQLError("Le nom doit faire au moins 3 caractères", extensions={"code": "BAD_USER_INPUT"})
        if input.initial_stock < 0:
            raise GraphQLError("initialStock ne peut pas être négatif", extensions={"code": "BAD_USER_INPUT"})
        data = strawberry.asdict(input)
        initial_stock, warehouse_id = data.pop("initial_stock"), data.pop("warehouse_id")
        doc = repo(info).create(data)
        # Lien Catalogue -> Stock : sans ligne de stock, le produit ne pourrait jamais être commandé.
        # Si le Stock échoue, on retire le produit qu'on vient de créer : pas de produit « à moitié créé ».
        try:
            info.context["inventory"].create_stock(doc["product_id"], initial_stock, warehouse_id)
        except (ServiceUnavailable, DownstreamError) as e:
            repo(info).delete(doc["product_id"])
            log.error("création du produit %s annulée : stock impossible (%s)", doc["product_id"], e)
            code = "SERVICE_UNAVAILABLE" if isinstance(e, ServiceUnavailable) else "BAD_USER_INPUT"
            raise GraphQLError("Création annulée : le service Stock n'a pas pu créer la ligne de stock", extensions={"code": code})
        return to_product(doc)

    @strawberry.mutation
    def update_product(self, info: Info, product_id: int, input: ProductUpdate) -> Product:
        require(info, WRITE_ROLES)
        check_price(input.price_cents)
        try:
            return to_product(repo(info).update(product_id, strawberry.asdict(input)))
        except ProductNotFound:
            raise not_found(product_id)

    @strawberry.mutation
    def archive_product(self, info: Info, product_id: int) -> Product:
        require(info, WRITE_ROLES)
        try:
            return to_product(repo(info).set_status(product_id, "inactive"))
        except ProductNotFound:
            raise not_found(product_id)

    @strawberry.mutation
    def reactivate_product(self, info: Info, product_id: int) -> Product:
        require(info, WRITE_ROLES)
        try:
            return to_product(repo(info).set_status(product_id, "active"))
        except ProductNotFound:
            raise not_found(product_id)

    @strawberry.mutation
    def delete_product(self, info: Info, product_id: int) -> bool:
        require(info, WRITE_ROLES)
        # Règle métier : un produit déjà commandé ne se supprime pas, on l'archive.
        # On demande au service Commandes (jamais à sa base) ; s'il ne répond pas, on refuse par prudence.
        doc = repo(info).get(product_id)
        if doc is None:
            raise not_found(product_id)
        try:
            ordered = info.context["orders"].product_order_count(product_id)
            if ordered:
                raise GraphQLError(f"Produit déjà commandé ({ordered} ligne(s) de commande) : suppression refusée, "
                                   "archivez-le (archiveProduct)", extensions={"code": "CONFLICT"})
            info.context["inventory"].delete_stock(product_id)      # on retire aussi sa ligne de stock
        except (ServiceUnavailable, DownstreamError) as e:
            log.error("suppression du produit %s refusée : %s", product_id, e)
            raise GraphQLError("Suppression impossible : vérification auprès des services Commandes/Stock impossible, "
                               "réessayez", extensions={"code": "SERVICE_UNAVAILABLE"})
        return repo(info).delete(product_id)


schema = strawberry.Schema(query=Query, mutation=Mutation)
