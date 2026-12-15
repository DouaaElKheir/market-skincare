import os
import sys
import time

import jwt
import pytest

os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def make_token(roles, sub="malak@market.test"):
    now = int(time.time())
    return jwt.encode({"sub": sub, "roles": roles, "type": "access", "iat": now, "exp": now + 300},
                      os.environ["JWT_SECRET"], algorithm="HS256")


@pytest.fixture
def headers():
    return lambda roles=("admin",), sub="malak@market.test": {"Authorization": "Bearer " + make_token(list(roles), sub)}


@pytest.fixture(autouse=True)
def reset_rate_limit():
    from app.routers import chat
    chat._hits.clear()
    yield
