"""Modèles Pydantic : copie fidèle du contrat contracts/openapi/auth.yaml."""
from typing import List, Literal

from pydantic import BaseModel, Field

Role = Literal["admin", "catalog_manager", "analyst", "logistics", "service_account"]


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class Tokens(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int


class Me(BaseModel):
    sub: str
    roles: List[str]
    exp: int


class User(BaseModel):
    id: int
    email: str
    is_active: bool
    roles: List[str]


class UserCreate(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8)
    roles: List[Role] = Field(min_length=1)
