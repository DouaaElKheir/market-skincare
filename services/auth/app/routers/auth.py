"""Routes du service Auth (implémentent contracts/openapi/auth.yaml)."""
import logging
from typing import List

import jwt
from fastapi import APIRouter, Depends, HTTPException, Response

from app import tokens
from app.db import get_conn
from app.repositories import users_repository as repo
from app.schemas import LoginRequest, Me, RefreshRequest, Tokens, User, UserCreate
from app.security import current_user, decode_token, require_role

log = logging.getLogger("auth")
router = APIRouter(prefix="/v1")

BAD_LOGIN = "Email ou mot de passe incorrect"   # même message dans tous les cas : on ne révèle pas si l'email existe


@router.post("/auth/login", response_model=Tokens)
def login(body: LoginRequest, conn=Depends(get_conn)):
    user = repo.find_by_email(conn, body.email)
    if user is None or not user["is_active"] or not repo.check_password(body.password, user["password_hash"]):
        log.warning("401 connexion refusée pour %s", body.email)
        raise HTTPException(401, BAD_LOGIN)
    log.info("connexion réussie : utilisateur %s %s", user["id"], user["roles"])
    return tokens.issue(user)


@router.post("/auth/refresh", response_model=Tokens)
def refresh(body: RefreshRequest, conn=Depends(get_conn)):
    try:
        claims = decode_token(body.refresh_token)
    except jwt.PyJWTError:
        raise HTTPException(401, "Jeton de renouvellement invalide ou expiré")
    if claims.get("type") != "refresh":
        raise HTTPException(401, "Ce n'est pas un jeton de renouvellement")
    user = repo.find_by_id(conn, int(claims["sub"]))   # on relit les rôles : un rôle retiré n'est plus donné
    if user is None or not user["is_active"]:
        raise HTTPException(401, "Utilisateur désactivé")
    return tokens.issue(user)


@router.get("/auth/me", response_model=Me)
def me(user=Depends(current_user)):
    return user


@router.get("/auth/verify")
def verify(response: Response, user=Depends(current_user)):
    # Appelée par l'API gateway pour chaque requête : 200 = laisser passer, 401 = bloquer
    response.headers["X-User-Id"] = user["sub"]
    response.headers["X-User-Roles"] = ",".join(user.get("roles", []))
    return {"valid": True}


@router.get("/admin/users", response_model=List[User], dependencies=[Depends(require_role("admin"))])
def list_users(conn=Depends(get_conn)):
    return repo.list_users(conn)


@router.post("/admin/users", response_model=User, status_code=201)
def create_user(body: UserCreate, admin=Depends(require_role("admin")), conn=Depends(get_conn)):
    user = repo.create_user(conn, body.email, body.password, body.roles)
    if user is None:
        raise HTTPException(409, "Cet email est déjà utilisé")
    log.info("admin %s a créé l'utilisateur %s avec les rôles %s", admin["sub"], body.email, body.roles)
    return user
