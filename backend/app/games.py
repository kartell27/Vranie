"""Ручки партии: состояние, ход, продолжение, проверка, выход."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import game_service, models
from app.deps import get_current_user, get_db
from app.game_service import GameError

router = APIRouter(tags=["games"])


class MoveRequest(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=3)
    claim_rank_id: int | None = None


def _run(fn, *args):
    """Переводит ошибки правил игры в HTTP-ответы."""
    try:
        return fn(*args)
    except GameError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


@router.get("/games/{game_id}")
def get_state(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    game = _run(game_service._get_game, db, game_id)
    rows = (
        db.query(models.GamePlayer, models.User.username)
        .join(models.User, models.User.id == models.GamePlayer.user_id)
        .filter(models.GamePlayer.game_id == game_id)
        .order_by(models.GamePlayer.position)
        .all()
    )
    claim_rank = db.get(models.Rank, game.claim_rank_id) if game.claim_rank_id else None
    member = db.get(models.GamePlayer, (game_id, user.id))
    hand = (
        [h.card_id for h in db.query(models.Hand).filter_by(game_id=game_id, user_id=user.id).order_by(models.Hand.card_id).all()]
        if member is not None
        else []
    )
    # какие подсказки текущий игрок уже потратил в этой партии
    hints = {
        "poll_used": member is not None
        and db.query(models.Poll).filter_by(game_id=game_id, asker_id=user.id).first() is not None,
        "friend_used": member is not None
        and db.query(models.Message)
        .filter_by(game_id=game_id, sender_id=user.id, kind="hint_request")
        .first()
        is not None,
    }
    # кто проиграл: из события завершения партии
    finished_event = (
        db.query(models.GameEvent)
        .filter_by(game_id=game_id, event_type="game_finished")
        .order_by(models.GameEvent.id.desc())
        .first()
    )
    loser_id = finished_event.payload.get("loser_id") if finished_event else None
    loser = db.get(models.User, loser_id).username if loser_id else None
    # живой лог партии: считается по журналу событий, без раскрытия карт
    names = {u.id: u.username for u in db.query(models.User).all()}
    rank_names = {r.id: r.name for r in db.query(models.Rank).all()}
    events = (
        db.query(models.GameEvent)
        .filter_by(game_id=game_id)
        .order_by(models.GameEvent.id.desc())
        .limit(25)
        .all()
    )
    log = []
    for ev in reversed(events):
        p = ev.payload or {}
        if ev.event_type in ("move_made", "move_continued"):
            who = names.get(p.get("user_id"), "?")
            rank = rank_names.get(p.get("claim_rank_id"), "?")
            if ev.event_type == "move_made":
                log.append(f"{who} заявил {p.get('claim_size')} карт «{rank}»")
            else:
                log.append(f"{who} добавил {p.get('claim_size')} карт заявленных «{rank}»")
        elif ev.event_type == "bluff_checked":
            checker = names.get(p.get("checker_id"), "?")
            taken = names.get(p.get("taken_by"), "?")
            if p.get("result") == "lie":
                log.append(f"{checker} проверил: враньё, стопку забрал {taken}")
            else:
                log.append(f"{checker} проверил: правда, стопку забрал {taken}")
        elif ev.event_type == "four_discarded":
            who = names.get(p.get("user_id"), "?")
            rank = rank_names.get(p.get("rank_id"), "?")
            log.append(f"{who} сбросил четвёрку «{rank}» в биту")
        elif ev.event_type == "player_out":
            log.append(f"{names.get(p.get('user_id'), '?')} выбыл из партии")
        elif ev.event_type == "player_left":
            log.append(f"{names.get(p.get('user_id'), '?')} вышел из партии")
        elif ev.event_type == "game_finished":
            log.append(f"партия завершена, проиграл {loser or 'неизвестно'}")
        elif ev.event_type == "game_started":
            log.append("партия началась")
    return {
        "id": game.id,
        "status": game.status,
        "current_turn_user_id": game.current_turn_user_id,
        "claim_rank": claim_rank.name if claim_rank else None,
        "is_your_turn": game.current_turn_user_id == user.id and game.status == "active",
        "is_player": member is not None,
        "hints": hints,
        "loser": loser,
        "players": [
            {
                "user_id": player.user_id,
                "username": username,
                "position": player.position,
                "cards_count": player.cards_count,
                "status": player.status,
            }
            for player, username in rows
        ],
        "pile_count": game_service._pile_count(db, game_id),
        "your_cards": hand,
        "log": log,
    }


@router.post("/games/{game_id}/move")
def make_move(
    game_id: int,
    data: MoveRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _run(game_service.make_move, db, game_id, user.id, data.card_ids, data.claim_rank_id)
    db.commit()
    return {"ok": True}


@router.post("/games/{game_id}/continue")
def continue_move(
    game_id: int,
    data: MoveRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _run(game_service.continue_move, db, game_id, user.id, data.card_ids)
    db.commit()
    return {"ok": True}


@router.post("/games/{game_id}/check")
def check_bluff(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    check = _run(game_service.check_bluff, db, game_id, user.id)
    db.commit()
    return {"result": check.result}


@router.post("/games/{game_id}/leave", status_code=204)
def leave_game(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _run(game_service.leave_game, db, game_id, user.id)
    db.commit()
