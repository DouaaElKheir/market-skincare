"""Fabrication des jetons JWT (signés avec JWT_SECRET, algorithme HS256)."""
import time

import jwt

from app import config
from app.security import JWT_ALGORITHM, JWT_SECRET


def _make(user_id, roles, token_type, ttl):
    now = int(time.time())
    claims = {"sub": str(user_id), "roles": sorted(roles), "type": token_type, "iat": now, "exp": now + ttl}
    return jwt.encode(claims, JWT_SECRET, algorithm=JWT_ALGORITHM)


def issue(user):
    return {
        "access_token": _make(user["id"], user["roles"], "access", config.ACCESS_TTL_S),
        "refresh_token": _make(user["id"], user["roles"], "refresh", config.REFRESH_TTL_S),
        "token_type": "bearer",
        "expires_in": config.ACCESS_TTL_S,
    }
