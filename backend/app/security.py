"""Работа с паролями и токенами."""

import hashlib
import os
import secrets
from datetime import datetime, timedelta

import bcrypt
import jwt

# В продакшене ключ задаётся через переменную окружения, здесь значение для разработки
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-me-0123456789abcdef")
ALGORITHM = "HS256"
ACCESS_TOKEN_TTL = timedelta(minutes=30)
REFRESH_TOKEN_TTL = timedelta(days=30)


def utcnow() -> datetime:
    """Текущее время в UTC без часового пояса, как в нашей базе."""
    return datetime.utcnow()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def create_access_token(user_id: int) -> str:
    payload = {
        "sub": str(user_id),  # кто владелец токена
        "exp": utcnow() + ACCESS_TOKEN_TTL,
        "type": "access",
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> int:
    """Проверяет подпись и срок действия, возвращает id пользователя."""
    payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return int(payload["sub"])


def generate_refresh_token() -> tuple[str, str, datetime]:
    """Создаёт refresh-токен.

    Возвращает тройку: сам токен (отдаём пользователю), его хэш (кладём в базу),
    срок действия. Храним хэш, а не сам токен: утечка базы не раскроет токены.
    """
    token = secrets.token_urlsafe(64)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expires_at = utcnow() + REFRESH_TOKEN_TTL
    return token, token_hash, expires_at


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
