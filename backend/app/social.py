"""Этап 6: наблюдатели и подсказки.

Подсказки, по одной за партию на игрока:
1. опрос «верю/не верю» среди зрителей партии;
2. вопрос другу (любому зарегистрированному пользователю), друг отвечает верю/не верю.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import game_service, models
from app.deps import get_current_user, get_db

router = APIRouter(tags=["social"])

POLL_TIMEOUT = timedelta(seconds=15)


class VoteRequest(BaseModel):
    believe: bool


class AskRequest(BaseModel):
    username: str


class ReplyRequest(BaseModel):
    believe: bool


def _err(e: game_service.GameError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


def _game_or_404(db: Session, game_id: int) -> models.Game:
    try:
        return game_service._get_game(db, game_id)
    except game_service.GameError as e:
        raise _err(e)


def _playing_player(db: Session, game_id: int, user_id: int) -> models.GamePlayer:
    player = db.get(models.GamePlayer, (game_id, user_id))
    if player is None or player.status != "playing":
        raise HTTPException(status_code=409, detail="only a playing player can do this")
    return player


def _is_spectator(db: Session, game_id: int, user_id: int) -> bool:
    return db.get(models.Spectator, (game_id, user_id)) is not None


def _poll_out(db: Session, poll: models.Poll, user_id: int) -> dict:
    votes = db.query(models.PollVote).filter_by(poll_id=poll.id).all()
    my = db.get(models.PollVote, (poll.id, user_id))
    asker = db.get(models.User, poll.asker_id)
    return {
        "id": poll.id,
        "asker": asker.username if asker else None,
        "status": poll.status,
        "believe": sum(1 for v in votes if v.believe),
        "not_believe": sum(1 for v in votes if not v.believe),
        "total": len(votes),
        "my_vote": ("believe" if my.believe else "not_believe") if my else None,
    }


def _maybe_close(db: Session, poll: models.Poll) -> None:
    """Опрос закрывается, когда проголосовали все зрители или вышло время."""
    if poll.status == "closed" or poll.created_at is None:
        return
    spectators = db.query(models.Spectator).filter_by(game_id=poll.game_id).count()
    votes = db.query(models.PollVote).filter_by(poll_id=poll.id).count()
    if (spectators > 0 and votes >= spectators) or datetime.now() - poll.created_at > POLL_TIMEOUT:
        poll.status = "closed"


# ---------- наблюдатели ----------


@router.get("/games")
def list_active_games(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Активные партии, чтобы выбрать, за какой следить."""
    games = (
        db.query(models.Game)
        .filter_by(status="active")
        .order_by(models.Game.id.desc())
        .all()
    )
    changed = False
    for game in games:
        changed = game_service._sync_presence(db, game) or changed
    if changed:
        db.commit()
    out = []
    for game in games:
        if game.status != "active":
            continue
        players = (
            db.query(models.User.username)
            .join(models.GamePlayer, models.GamePlayer.user_id == models.User.id)
            .filter(models.GamePlayer.game_id == game.id)
            .order_by(models.GamePlayer.position)
            .all()
        )
        out.append(
            {
                "id": game.id,
                "players": [p[0] for p in players],
                "spectators_count": db.query(models.Spectator).filter_by(game_id=game.id).count(),
                "you_spectate": _is_spectator(db, game.id, user.id),
            }
        )
    return out


@router.post("/games/{game_id}/spectate", status_code=204)
def spectate(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _game_or_404(db, game_id)
    if db.get(models.GamePlayer, (game_id, user.id)) is not None:
        raise HTTPException(status_code=409, detail="players cannot be spectators")
    if not _is_spectator(db, game_id, user.id):
        db.add(models.Spectator(game_id=game_id, user_id=user.id))
        db.commit()
    return None


@router.delete("/games/{game_id}/spectate", status_code=204)
def stop_spectate(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    row = db.get(models.Spectator, (game_id, user.id))
    if row is not None:
        db.delete(row)
        db.commit()
    return None


# ---------- подсказка 1: опрос среди зрителей ----------


@router.post("/games/{game_id}/polls", status_code=201)
def create_poll(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        game = game_service._get_active_game(db, game_id, user.id)
    except game_service.GameError as e:
        raise _err(e)
    _playing_player(db, game_id, user.id)
    if game.current_turn_user_id != user.id:
        raise HTTPException(status_code=409, detail="poll is only for the player whose turn it is")
    if game_service._pile_count(db, game_id) == 0:
        raise HTTPException(status_code=409, detail="nothing to believe or not yet: pile is empty")
    if db.query(models.Spectator).filter_by(game_id=game_id).count() == 0:
        raise HTTPException(status_code=409, detail="no spectators to ask yet")
    used = db.query(models.Poll).filter_by(game_id=game_id, asker_id=user.id).first()
    if used is not None:
        raise HTTPException(status_code=409, detail="poll hint already used this game")

    poll = models.Poll(game_id=game_id, asker_id=user.id)
    db.add(poll)
    db.commit()
    db.refresh(poll)
    return _poll_out(db, poll, user.id)


@router.get("/games/{game_id}/polls/current")
def current_poll(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    game = _game_or_404(db, game_id)
    if game_service._sync_presence(db, game, user.id):
        db.commit()
    poll = (
        db.query(models.Poll)
        .filter_by(game_id=game_id)
        .order_by(models.Poll.id.desc())
        .first()
    )
    if poll is None:
        return None
    _maybe_close(db, poll)
    db.commit()
    db.refresh(poll)
    return _poll_out(db, poll, user.id)


@router.post("/games/{game_id}/polls/{poll_id}/vote", status_code=204)
def vote(
    game_id: int,
    poll_id: int,
    data: VoteRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    poll = db.get(models.Poll, poll_id)
    if poll is None or poll.game_id != game_id:
        raise HTTPException(status_code=404, detail="poll not found")
    _maybe_close(db, poll)
    if poll.status != "open":
        raise HTTPException(status_code=409, detail="poll is closed")
    if not _is_spectator(db, game_id, user.id):
        raise HTTPException(status_code=409, detail="only spectators can vote")
    vote_row = db.get(models.PollVote, (poll_id, user.id))
    if vote_row is None:
        db.add(models.PollVote(poll_id=poll_id, voter_id=user.id, believe=data.believe))
    else:
        vote_row.believe = data.believe
    db.commit()
    return None


# ---------- подсказка 2: совет друга ----------


@router.post("/games/{game_id}/hints/ask", status_code=201)
def ask_friend(
    game_id: int,
    data: AskRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        game = game_service._get_active_game(db, game_id, user.id)
    except game_service.GameError as e:
        raise _err(e)
    _playing_player(db, game_id, user.id)
    if game.current_turn_user_id != user.id:
        raise HTTPException(status_code=409, detail="friend hint is only for the player whose turn it is")
    if game_service._pile_count(db, game_id) == 0:
        raise HTTPException(status_code=409, detail="nothing to believe or not yet: pile is empty")

    used = (
        db.query(models.Message)
        .filter_by(game_id=game_id, sender_id=user.id, kind="hint_request")
        .first()
    )
    if used is not None:
        raise HTTPException(status_code=409, detail="friend hint already used this game")

    friend = db.query(models.User).filter_by(username=data.username).first()
    if friend is None:
        raise HTTPException(status_code=404, detail="user not found")
    if friend.id == user.id:
        raise HTTPException(status_code=409, detail="cannot ask yourself")

    rank = db.get(models.Rank, game.claim_rank_id) if game.claim_rank_id else None
    if rank:
        question = (
            f"Партия №{game_id}: твой друг {user.username} спрашивает совета: "
            f"верить заявке «{rank.name}» или нет?"
        )
    else:
        question = f"Партия №{game_id}: твой друг {user.username} спрашивает совета: верить или нет?"
    msg = models.Message(
        sender_id=user.id,
        receiver_id=friend.id,
        game_id=game_id,
        kind="hint_request",
        body=question,
    )
    db.add(msg)
    db.commit()
    return {"id": msg.id, "friend": friend.username}


@router.get("/messages/inbox")
def inbox(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        db.query(models.Message, models.User.username)
        .join(models.User, models.User.id == models.Message.sender_id)
        .filter(models.Message.receiver_id == user.id)
        .order_by(models.Message.id.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": msg.id,
            "from": username,
            "kind": msg.kind,
            "body": msg.body,
            "game_id": msg.game_id,
            "answered": msg.read_at is not None,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        }
        for msg, username in rows
    ]


@router.post("/messages/{message_id}/reply")
def reply(
    message_id: int,
    data: ReplyRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    msg = db.get(models.Message, message_id)
    if msg is None:
        raise HTTPException(status_code=404, detail="message not found")
    if msg.receiver_id != user.id:
        raise HTTPException(status_code=403, detail="not your message")
    if msg.kind != "hint_request":
        raise HTTPException(status_code=409, detail="nothing to answer here")
    if msg.read_at is not None:
        raise HTTPException(status_code=409, detail="already answered")

    msg.read_at = datetime.now()
    db.add(
        models.Message(
            sender_id=user.id,
            receiver_id=msg.sender_id,
            game_id=msg.game_id,
            kind="hint_reply",
            body="верю" if data.believe else "не верю",
        )
    )
    db.commit()
    return {"ok": True}
