"""Этап 7: рейтинг, статистика, история партий и реплей."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import game_service, models
from app.deps import get_current_user, get_db

router = APIRouter(tags=["stats"])


@router.get("/leaderboard")
def leaderboard(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Таблица лидеров из представления leaderboard."""
    rows = db.execute(text("SELECT * FROM leaderboard")).mappings().all()
    return [dict(r) for r in rows]


@router.get("/bluff-stats")
def bluff_stats(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Кто как врёт: успешные и пойманные блефы из представления."""
    rows = db.execute(text("SELECT * FROM bluff_stats_view")).mappings().all()
    return [dict(r) for r in rows]


@router.get("/users/me/stats")
def my_stats(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Профиль: рейтинг, статистика и история его изменений."""
    stats = db.get(models.UserStats, user.id)
    history = (
        db.query(models.RatingHistory, models.Game.finished_at)
        .join(models.Game, models.Game.id == models.RatingHistory.game_id)
        .filter(models.RatingHistory.user_id == user.id)
        .order_by(models.RatingHistory.id.desc())
        .limit(20)
        .all()
    )
    return {
        "username": user.username,
        "rating": user.rating,
        "games_played": stats.games_played if stats else 0,
        "wins": stats.wins if stats else 0,
        "losses": stats.losses if stats else 0,
        "bluffs_success": stats.bluffs_success if stats else 0,
        "bluffs_caught": stats.bluffs_caught if stats else 0,
        "rating_history": [
            {
                "game_id": row.game_id,
                "before": row.rating_before,
                "after": row.rating_after,
                "delta": row.rating_after - row.rating_before,
                "played_at": finished_at.isoformat() if finished_at else None,
            }
            for row, finished_at in history
        ],
    }


@router.get("/games/{game_id}/replay")
def replay(
    game_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Повтор партии: ходы в порядке событий, карты раскрыты.

    Состав хода хранится в журнале событий, потому что живая стопка
    (pile_cards) между ходами разбирается и не сохраняет историю.
    """
    try:
        game_service._get_game(db, game_id)
    except game_service.GameError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    events = (
        db.query(models.GameEvent)
        .filter_by(game_id=game_id)
        .order_by(models.GameEvent.id)
        .all()
    )
    names = {u.id: u.username for u in db.query(models.User).all()}
    ranks = {r.id: r.name for r in db.query(models.Rank).all()}
    suit_names = ["♠", "♥", "♦", "♣"]
    cards_by_id = {c.id: c for c in db.query(models.Card).all()}

    out = []
    for event in events:
        if event.event_type not in ("move_made", "move_continued", "bluff_checked"):
            continue
        p = event.payload
        entry: dict = {
            "n": len(out) + 1,
            "event": event.event_type,
            "username": names.get(p.get("user_id") if event.event_type != "bluff_checked" else p.get("checker_id"), "?"),
        }
        if event.event_type in ("move_made", "move_continued"):
            entry["type"] = "move" if event.event_type == "move_made" else "continue"
            entry["claim"] = ranks.get(p.get("claim_rank_id"))
            entry["count"] = p.get("claim_size")
            entry["cards"] = [
                f"{ranks[cards_by_id[cid].rank_id]}{suit_names[cards_by_id[cid].suit_id - 1]}"
                for cid in p.get("card_ids", [])
                if cid in cards_by_id
            ]
        else:  # bluff_checked
            entry["type"] = "check"
            entry["result"] = p.get("result")
            entry["checked_user"] = names.get(p.get("author_id"))
            entry["taken_by"] = names.get(p.get("taken_by"))
        out.append(entry)
    return {"game_id": game_id, "moves": out}
