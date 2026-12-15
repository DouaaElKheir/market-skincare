"""
Sécurité commune à tous les services : vérification du JWT et des rôles (RBAC).
Ce fichier est IDENTIQUE dans chaque service (app/security.py).
  - 401 : non identifié  -> jeton absent, mal formé, mauvaise signature ou expiré
  - 403 : identifié mais interdit -> le rôle du jeton ne permet pas l'action
Chaque refus est écrit dans les logs (date, utilisateur, action), comme demandé par le sujet.
"""
import logging
import os
import time

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

log = logging.getLogger("security")

JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-a-changer")   # la vraie valeur vient du .env
JWT_ALGORITHM = "HS256"

bearer = HTTPBearer(auto_error=False)    # lit l'en-tête « Authorization: Bearer <jeton> »


def decode_token(token: str) -> dict:
    """Vérifie la signature et la date d'expiration ; lève une erreur jwt sinon."""
    return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"require": ["exp", "sub"]})


def current_user(request: Request, creds: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    action = f"{request.method} {request.url.path}"
    if creds is None:
        log.warning("401 sans jeton -> %s", action)
        raise HTTPException(401, "Jeton manquant", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = decode_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        log.warning("401 jeton expiré -> %s", action)
        raise HTTPException(401, "Jeton expiré", headers={"WWW-Authenticate": "Bearer"})
    except jwt.PyJWTError:
        log.warning("401 jeton invalide -> %s", action)
        raise HTTPException(401, "Jeton invalide", headers={"WWW-Authenticate": "Bearer"})
    if claims.get("type", "access") != "access":
        raise HTTPException(401, "Ce jeton n'est pas un jeton d'accès")
    return claims


def require_role(*allowed: str):
    """Contrôle réutilisable : @router.get(..., dependencies=[Depends(require_role("admin", "analyst"))])
    En cas de doute, on refuse (principe du moindre droit)."""
    def checker(request: Request, user: dict = Depends(current_user)) -> dict:
        roles = set(user.get("roles", []))
        if not roles.intersection(allowed):
            log.warning("403 utilisateur=%s roles=%s -> %s %s (autorisés : %s)",
                        user["sub"], sorted(roles), request.method, request.url.path, ",".join(allowed))
            raise HTTPException(403, f"Rôle insuffisant : il faut l'un de {sorted(allowed)}")
        return user
    return checker


def service_token(service_name: str, ttl_s: int = 60) -> str:
    """Jeton court pour les appels ENTRE services (rôle service_account, 60 secondes)."""
    now = int(time.time())
    return jwt.encode({"sub": f"svc:{service_name}", "roles": ["service_account"], "type": "access",
                       "iat": now, "exp": now + ttl_s}, JWT_SECRET, algorithm=JWT_ALGORITHM)
