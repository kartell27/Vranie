"""Общие зависимости FastAPI: подключение к базе и текущий пользователь."""

from collections.abc import Generator

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal
from app.security import decode_access_token

# схема авторизации: заголовок "Authorization: Bearer <токен>"
bearer = HTTPBearer(auto_error=False)


def get_db() -> Generator[Session, None, None]:
    """Открывает сессию базы на время запроса и закрывает её после."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> models.User:
    """Достаёт пользователя из access-токена. Вешается на защищённые ручки."""
    if creds is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    try:
        user_id = decode_access_token(creds.credentials)
    except Exception:
        raise HTTPException(status_code=401, detail="invalid or expired token")
    user = db.get(models.User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="user not found")
    return user
