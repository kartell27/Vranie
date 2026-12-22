"""Схемы запросов и ответов API (Pydantic-модели)."""

from pydantic import BaseModel, Field


# ---------- Пользователи и токены ----------

class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=6, max_length=128)


class UserLogin(BaseModel):
    username: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    username: str
    rating: int

    model_config = {"from_attributes": True}


# ---------- Лобби ----------

class LobbyCreate(BaseModel):
    max_players: int = Field(default=8, ge=2, le=8)


class LobbyPlayerOut(BaseModel):
    username: str
    is_ready: bool
    is_owner: bool


class LobbyOut(BaseModel):
    id: int
    status: str
    max_players: int
    players: list[LobbyPlayerOut]


class LobbyListOut(BaseModel):
    id: int
    owner: str
    players_count: int
    max_players: int


class ChatMessageOut(BaseModel):
    username: str
    text: str
    created_at: str
