"""
Tests du service Auth sur un VRAI PostgreSQL (schéma chargé). Exemple :
  DATABASE_URL=postgresql://auth_svc:changeme@localhost:5432/market DEMO_PASSWORD=demo-pass-123 JWT_SECRET=test pytest -q
"""
import os
import time
import uuid

import jwt
from fastapi.testclient import TestClient

from app.main import app
from app.security import JWT_SECRET

PWD = os.environ["DEMO_PASSWORD"]


def client():
    return TestClient(app)          # « with » déclenche le démarrage (création des comptes de démo)


def login(c, email, pwd=PWD):
    return c.post("/v1/auth/login", json={"email": email, "password": pwd})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_ok_and_token_content():
    with client() as c:
        r = login(c, "admin@market.test")
        assert r.status_code == 200 and r.json()["expires_in"] == 900
        claims = jwt.decode(r.json()["access_token"], JWT_SECRET, algorithms=["HS256"])
        assert claims["roles"] == ["admin"] and claims["type"] == "access"
        assert "email" not in claims                                  # pas de donnée sensible dans le jeton
        assert claims["exp"] - claims["iat"] == 900


def test_login_refused_same_message():
    with client() as c:
        wrong_pwd = login(c, "admin@market.test", "mauvais")
        unknown = login(c, "inconnu@market.test")
        assert wrong_pwd.status_code == unknown.status_code == 401
        assert wrong_pwd.json() == unknown.json()                     # on ne révèle pas si l'email existe


def test_password_is_hashed():
    import psycopg
    with client():
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            h = conn.execute("SELECT password_hash FROM auth.users WHERE email = 'admin@market.test'").fetchone()[0]
    assert h.startswith("$2") and PWD not in h                         # format bcrypt, jamais en clair


def test_me_and_verify():
    with client() as c:
        tok = login(c, "analyst@market.test").json()["access_token"]
        assert c.get("/v1/auth/me", headers=bearer(tok)).json()["roles"] == ["analyst"]
        v = c.get("/v1/auth/verify", headers=bearer(tok))
        assert v.status_code == 200 and v.headers["X-User-Roles"] == "analyst"
        assert c.get("/v1/auth/verify").status_code == 401             # sans jeton
        assert c.get("/v1/auth/verify", headers=bearer("abc.def.ghi")).status_code == 401


def test_expired_and_forged_tokens():
    with client() as c:
        expired = jwt.encode({"sub": "1", "roles": ["admin"], "exp": int(time.time()) - 10}, JWT_SECRET, algorithm="HS256")
        forged = jwt.encode({"sub": "1", "roles": ["admin"], "exp": int(time.time()) + 600}, "autre-cle", algorithm="HS256")
        assert c.get("/v1/auth/me", headers=bearer(expired)).json()["detail"] == "Jeton expiré"
        assert c.get("/v1/auth/me", headers=bearer(forged)).status_code == 401   # signature fausse


def test_refresh():
    with client() as c:
        t = login(c, "logistics@market.test").json()
        r = c.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
        assert r.status_code == 200
        # un jeton d'accès ne peut pas servir de jeton de renouvellement, et inversement
        assert c.post("/v1/auth/refresh", json={"refresh_token": t["access_token"]}).status_code == 401
        assert c.get("/v1/auth/me", headers=bearer(t["refresh_token"])).status_code == 401


def test_admin_only_user_management():
    with client() as c:
        admin = login(c, "admin@market.test").json()["access_token"]
        analyst = login(c, "analyst@market.test").json()["access_token"]
        email = f"new-{uuid.uuid4().hex[:6]}@market.test"
        body = {"email": email, "password": "motdepasse-long", "roles": ["analyst", "logistics"]}
        assert c.post("/v1/admin/users", json=body, headers=bearer(analyst)).status_code == 403
        assert c.post("/v1/admin/users", json=body).status_code == 401
        created = c.post("/v1/admin/users", json=body, headers=bearer(admin))
        assert created.status_code == 201 and sorted(created.json()["roles"]) == ["analyst", "logistics"]
        assert c.post("/v1/admin/users", json=body, headers=bearer(admin)).status_code == 409
        assert login(c, email, "motdepasse-long").status_code == 200
        assert c.post("/v1/admin/users", json={**body, "roles": ["superuser"]}, headers=bearer(admin)).status_code == 422
