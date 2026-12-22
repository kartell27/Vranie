"""Ручки регистрации и входа."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models, schemas
from app.deps import get_current_user, get_db
from app.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    utcnow,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_tokens(db: Session, user: models.User) -> schemas.TokenPair:
    """Создаёт пару токенов для пользователя и пишет refresh в базу."""
    refresh_token, token_hash, expires_at = generate_refresh_token()
    db.add(models.RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
    db.commit()
    return schemas.TokenPair(
        access_token=create_access_token(user.id),
        refresh_token=refresh_token,
    )


def _get_valid_refresh(db: Session, refresh_token: str) -> models.RefreshToken:
    """Ищет действующий refresh-токен, иначе 401."""
    token_hash = hash_refresh_token(refresh_token)
    row = (
        db.query(models.RefreshToken)
        .filter_by(token_hash=token_hash, revoked=False)
        .first()
    )
    if row is None or row.expires_at < utcnow():
        raise HTTPException(status_code=401, detail="invalid refresh token")
    return row


@router.post("/register", response_model=schemas.UserOut, status_code=201)
def register(data: schemas.UserCreate, db: Session = Depends(get_db)):
    existing = (
        db.query(models.User).filter(models.User.username == data.username).first()
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="username already taken")
    user = models.User(
        username=data.username,
        password_hash=hash_password(data.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=schemas.TokenPair)
def login(data: schemas.UserLogin, db: Session = Depends(get_db)):
    user = (
        db.query(models.User).filter(models.User.username == data.username).first()
    )
    # одинаковый ответ при неверном логине и пароле, чтобы не подсказывать взломщику
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="wrong username or password")
    return _issue_tokens(db, user)


@router.post("/refresh", response_model=schemas.TokenPair)
def refresh(data: schemas.RefreshRequest, db: Session = Depends(get_db)):
    row = _get_valid_refresh(db, data.refresh_token)
    # ротация: старый refresh-токен отзывается, выдаётся новая пара
    row.revoked = True
    db.flush()
    user = db.get(models.User, row.user_id)
    return _issue_tokens(db, user)


@router.post("/logout", status_code=204)
def logout(
    data: schemas.RefreshRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    row = _get_valid_refresh(db, data.refresh_token)
    if row.user_id != user.id:
        raise HTTPException(status_code=403, detail="refresh token belongs to another user")
    row.revoked = True
    db.commit()
