"""Ручки лобби: создание, список, вход, выход, готовность."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import game_service, models, schemas, ws
from app.deps import get_current_user, get_db
from app.game_service import GameError

router = APIRouter(prefix="/lobbies", tags=["lobbies"])


def _lobby_or_404(db: Session, lobby_id: int) -> models.Lobby:
    lobby = db.get(models.Lobby, lobby_id)
    if lobby is None:
        raise HTTPException(status_code=404, detail="lobby not found")
    return lobby


def _serialize(db: Session, lobby: models.Lobby) -> schemas.LobbyOut:
    rows = (
        db.query(models.LobbyPlayer, models.User.username)
        .join(models.User, models.User.id == models.LobbyPlayer.user_id)
        .filter(models.LobbyPlayer.lobby_id == lobby.id)
        .all()
    )
    players = [
        schemas.LobbyPlayerOut(
            username=username,
            is_ready=member.is_ready,
            is_owner=member.user_id == lobby.owner_id,
        )
        for member, username in rows
    ]
    return schemas.LobbyOut(
        id=lobby.id,
        status=lobby.status,
        max_players=lobby.max_players,
        players=players,
    )


@router.post("", response_model=schemas.LobbyOut, status_code=201)
async def create_lobby(
    data: schemas.LobbyCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    lobby = models.Lobby(owner_id=user.id, max_players=data.max_players)
    db.add(lobby)
    db.flush()
    db.add(models.LobbyPlayer(lobby_id=lobby.id, user_id=user.id))
    db.commit()
    db.refresh(lobby)
    return _serialize(db, lobby)


@router.get("", response_model=list[schemas.LobbyListOut])
def list_lobbies(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    lobbies = db.query(models.Lobby).filter(models.Lobby.status == "open").all()
    counts = dict(
        db.query(models.LobbyPlayer.lobby_id, func.count())
        .group_by(models.LobbyPlayer.lobby_id)
        .all()
    )
    result = []
    for lobby in lobbies:
        owner = db.get(models.User, lobby.owner_id)
        result.append(
            schemas.LobbyListOut(
                id=lobby.id,
                owner=owner.username,
                players_count=counts.get(lobby.id, 0),
                max_players=lobby.max_players,
            )
        )
    return result


@router.get("/{lobby_id}", response_model=schemas.LobbyOut)
def get_lobby(lobby_id: int, db: Session = Depends(get_db)):
    return _serialize(db, _lobby_or_404(db, lobby_id))


@router.post("/{lobby_id}/join", response_model=schemas.LobbyOut)
async def join_lobby(
    lobby_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    lobby = _lobby_or_404(db, lobby_id)
    if lobby.status != "open":
        raise HTTPException(status_code=409, detail="lobby is not open")
    if db.get(models.LobbyPlayer, (lobby_id, user.id)) is not None:
        # уже в этом лобби (например, вернулись после закрытия вкладки),
        # просто открываем его, это не ошибка
        return _serialize(db, lobby)
    players_count = (
        db.query(func.count())
        .filter(models.LobbyPlayer.lobby_id == lobby_id)
        .scalar()
    )
    if players_count >= lobby.max_players:
        raise HTTPException(status_code=409, detail="lobby is full")
    db.add(models.LobbyPlayer(lobby_id=lobby_id, user_id=user.id))
    db.commit()
    await ws.hub.broadcast(lobby_id, {"type": "user_joined", "username": user.username})
    return _serialize(db, lobby)


@router.post("/{lobby_id}/leave", status_code=204)
async def leave_lobby(
    lobby_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    lobby = _lobby_or_404(db, lobby_id)
    member = db.get(models.LobbyPlayer, (lobby_id, user.id))
    if member is None:
        raise HTTPException(status_code=404, detail="you are not in this lobby")
    if lobby.owner_id == user.id:
        # владелец ушёл, комната закрывается для всех
        lobby.status = "closed"
        db.query(models.LobbyPlayer).filter(
            models.LobbyPlayer.lobby_id == lobby_id
        ).delete()
        db.commit()
        await ws.hub.broadcast(lobby_id, {"type": "lobby_closed"})
    else:
        db.delete(member)
        db.commit()
        await ws.hub.broadcast(lobby_id, {"type": "user_left", "username": user.username})


@router.post("/{lobby_id}/start")
async def start_game(
    lobby_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    lobby = _lobby_or_404(db, lobby_id)
    if lobby.owner_id != user.id:
        raise HTTPException(status_code=403, detail="only the owner can start the game")
    members = db.query(models.LobbyPlayer).filter_by(lobby_id=lobby_id).all()
    if not all(m.is_ready for m in members):
        raise HTTPException(status_code=409, detail="not everyone is ready")
    try:
        game = game_service.start_game(db, lobby_id)
    except GameError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    db.commit()
    await ws.hub.broadcast(lobby_id, {"type": "game_started", "game_id": game.id})
    return {"game_id": game.id}


@router.post("/{lobby_id}/ready", response_model=schemas.LobbyOut)
async def toggle_ready(
    lobby_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _lobby_or_404(db, lobby_id)
    member = db.get(models.LobbyPlayer, (lobby_id, user.id))
    if member is None:
        raise HTTPException(status_code=404, detail="you are not in this lobby")
    member.is_ready = not member.is_ready
    db.commit()
    await ws.hub.broadcast(
        lobby_id,
        {"type": "ready", "username": user.username, "is_ready": member.is_ready},
    )
    return _serialize(db, _lobby_or_404(db, lobby_id))
