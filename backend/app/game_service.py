"""Игровое ядро «Враньё»: раздача, ходы, проверка блефа, завершение.

Все функции работают внутри одной транзакции вызывающего кода:
они делают только flush, а commit решает вызывать (REST-ручка
или тест с откатом). Правило четвёрок исполняет триггер базы.
"""

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app import models

RECONNECT_GRACE = timedelta(seconds=15)


class GameError(Exception):
    """Ошибка правил игры. status_code пригодится REST-слою."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# ---------- внутренние помощники ----------

def _log(db: Session, game_id: int, event_type: str, **payload) -> None:
    db.add(models.GameEvent(game_id=game_id, event_type=event_type, payload=payload))


def _get_game(db: Session, game_id: int) -> models.Game:
    game = db.get(models.Game, game_id)
    if game is None:
        raise GameError("game not found", 404)
    return game


def _get_active_game(
    db: Session, game_id: int, returning_user_id: int | None = None
) -> models.Game:
    game = _get_game(db, game_id)
    if game.status != "active":
        raise GameError("game is finished", 409)
    _sync_presence(db, game, returning_user_id)
    if game.status != "active":
        # Истёкший срок отсутствия должен сохраниться, хотя действие отклонено.
        db.commit()
        raise GameError("game is finished", 409)
    return game


def _get_player(db: Session, game_id: int, user_id: int) -> models.GamePlayer:
    player = db.get(models.GamePlayer, (game_id, user_id))
    if player is None:
        raise GameError("not a player of this game", 404)
    if player.status != "playing":
        raise GameError("player is not active", 409)
    return player


def _players_in_order(db: Session, game_id: int) -> list[models.GamePlayer]:
    # populate_existing: триггер в БД меняет cards_count/status мимо ORM,
    # без принудительного перечитывания получаем протухшие значения объектов
    return (
        db.query(models.GamePlayer)
        .filter_by(game_id=game_id)
        .order_by(models.GamePlayer.position)
        .populate_existing()
        .all()
    )


def _pass_turn(db: Session, game: models.Game, after_user_id: int) -> None:
    """Очередь переходит к следующему играющему по кругу после указанного."""
    players = _players_in_order(db, game.id)
    ids = [p.user_id for p in players]
    if after_user_id not in ids:
        game.current_turn_user_id = None
        return
    index = ids.index(after_user_id)
    for step in range(1, len(players) + 1):
        candidate = players[(index + step) % len(players)]
        if candidate.status == "playing":
            game.current_turn_user_id = candidate.user_id
            return
    game.current_turn_user_id = None


def _pile_count(db: Session, game_id: int) -> int:
    return (
        db.query(func.count())
        .select_from(models.PileCard)
        .filter_by(game_id=game_id)
        .scalar()
    )


def _validate_cards_in_hand(db: Session, game_id: int, user_id: int, card_ids: list[int]) -> None:
    if not 1 <= len(card_ids) <= 3:
        raise GameError("a move must contain 1 to 3 cards", 422)
    if len(set(card_ids)) != len(card_ids):
        raise GameError("duplicate cards in a move", 422)
    for card_id in card_ids:
        if db.get(models.Hand, (game_id, user_id, card_id)) is None:
            raise GameError(f"card {card_id} is not in your hand", 422)


def _require_turn(game: models.Game, user_id: int) -> None:
    if game.current_turn_user_id != user_id:
        raise GameError("not your turn", 409)


def _finish_game(db: Session, game: models.Game, loser_id: int | None) -> None:
    """Завершить активную партию с явно указанным проигравшим."""
    if game.status != "active":
        return
    game.status = "finished"
    game.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
    _log(db, game.id, "game_finished", loser_id=loser_id)
    # рейтинг и статистика считаются самой базой (процедура recalc_ratings)
    db.flush()  # событие завершения должно быть видно процедуре
    db.execute(text("CALL recalc_ratings(:gid)"), {"gid": game.id})


def _maybe_finish(db: Session, game: models.Game) -> None:
    """Партия кончается, когда остался один играющий: он и проиграл."""
    playing = [p for p in _players_in_order(db, game.id) if p.status == "playing"]
    if game.status == "active" and len(playing) <= 1:
        loser_id = playing[0].user_id if playing else None
        _finish_game(db, game, loser_id)


def _sync_presence(
    db: Session, game: models.Game, returning_user_id: int | None = None
) -> bool:
    """Завершить партию при истёкшем отсутствии либо снять таймер вернувшегося."""
    if game.status != "active":
        return False
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    players = _players_in_order(db, game.id)
    timed_out = [
        p
        for p in players
        if p.status == "playing"
        and p.disconnected_at is not None
        and now - p.disconnected_at > RECONNECT_GRACE
    ]
    if timed_out:
        loser = min(timed_out, key=lambda p: (p.disconnected_at, p.position))
        loser.status = "left"
        for player in players:
            if player.status == "playing":
                player.status = "finished"
            player.disconnected_at = None
        _log(db, game.id, "player_timed_out", user_id=loser.user_id)
        _finish_game(db, game, loser.user_id)
        db.flush()
        return True
    if returning_user_id is not None:
        for player in players:
            if (
                player.user_id == returning_user_id
                and player.status == "playing"
                and player.disconnected_at is not None
            ):
                player.disconnected_at = None
                db.flush()
                return True
    return False


def _user_pile_card_count(db: Session, game_id: int, user_id: int) -> int:
    """Сколько карт игрока сейчас лежит в стопке (их ещё могут проверить)."""
    return (
        db.query(func.count())
        .select_from(models.PileCard)
        .join(models.Move, models.Move.id == models.PileCard.move_id)
        .filter(
            models.PileCard.game_id == game_id,
            models.Move.user_id == user_id,
            models.Move.type.in_(["move", "continue"]),
        )
        .scalar()
    )


def _sweep_zero_card_players(db: Session, game: models.Game) -> None:
    """Выбывают игроки с нулём карт, чьи карты не лежат в стопке.

    Вызывается после забора стопки: у забирающего карты появились, а у
    кого-то другого могло остаться ноль карт на руке и ноль в стопке.
    """
    if game.status != "active":
        return
    for player in _players_in_order(db, game.id):
        if (
            player.status == "playing"
            and player.cards_count == 0
            and _user_pile_card_count(db, game.id, player.user_id) == 0
        ):
            player.status = "finished"
            _log(db, game.id, "player_out", user_id=player.user_id)


# ---------- публичные операции ----------

def start_game(db: Session, lobby_id: int, seed: int | None = None) -> models.Game:
    """Раздача: 32 карты, одна в прикуп, остальные по одной по кругу."""
    lobby = db.get(models.Lobby, lobby_id)
    if lobby is None:
        raise GameError("lobby not found", 404)
    if lobby.status != "open":
        raise GameError("lobby is not open", 409)
    members = db.query(models.LobbyPlayer).filter_by(lobby_id=lobby_id).all()
    if not 2 <= len(members) <= 8:
        raise GameError("a game needs 2 to 8 players", 409)

    rng = random.Random(seed)
    deck = [c.id for c in db.query(models.Card).all()]
    rng.shuffle(deck)

    game = models.Game(lobby_id=lobby_id, status="active", trump_card_id=deck[0])
    db.add(game)
    db.flush()

    order = members[:]
    rng.shuffle(order)
    for position, member in enumerate(order):
        db.add(
            models.GamePlayer(
                game_id=game.id, user_id=member.user_id, position=position
            )
        )
    db.flush()

    player_ids = [m.user_id for m in order]
    for index, card_id in enumerate(deck[1:]):
        db.add(
            models.Hand(
                game_id=game.id,
                user_id=player_ids[index % len(player_ids)],
                card_id=card_id,
            )
        )
    db.flush()  # триггер сразу сбросит четвёрки и посчитает карты

    lobby.status = "in_game"
    playing = [p for p in _players_in_order(db, game.id) if p.status == "playing"]
    game.current_turn_user_id = rng.choice(playing).user_id if playing else None
    _log(db, game.id, "game_started", first_turn_user_id=game.current_turn_user_id)
    _sweep_zero_card_players(db, game)
    _maybe_finish(db, game)
    db.flush()
    return game


def make_move(
    db: Session,
    game_id: int,
    user_id: int,
    card_ids: list[int],
    claim_rank_id: int,
) -> models.Move:
    """Свежая заявка. Разрешена только на пустой стопке."""
    game = _get_active_game(db, game_id, user_id)
    _get_player(db, game_id, user_id)
    _require_turn(game, user_id)
    if _pile_count(db, game_id) > 0:
        raise GameError("pile is not empty: continue or check", 409)
    if db.get(models.Rank, claim_rank_id) is None:
        raise GameError("unknown rank", 422)
    _validate_cards_in_hand(db, game_id, user_id, card_ids)

    move = models.Move(
        game_id=game_id,
        user_id=user_id,
        type="move",
        claim_rank_id=claim_rank_id,
        claim_size=len(card_ids),
    )
    db.add(move)
    db.flush()

    for card_id in card_ids:
        db.delete(db.get(models.Hand, (game_id, user_id, card_id)))
        db.add(models.PileCard(game_id=game_id, card_id=card_id, move_id=move.id))
    game.claim_rank_id = claim_rank_id
    _pass_turn(db, game, user_id)
    _log(
        db,
        game_id,
        "move_made",
        user_id=user_id,
        claim_rank_id=claim_rank_id,
        claim_size=len(card_ids),
        card_ids=card_ids,  # для реплея: стопка позже может уйти игроку
    )
    _sweep_zero_card_players(db, game)
    _maybe_finish(db, game)
    db.flush()
    return move


def continue_move(
    db: Session, game_id: int, user_id: int, card_ids: list[int]
) -> models.Move:
    """«Продолжаю те же»: тот же ранг, что у предыдущего игрока."""
    game = _get_active_game(db, game_id, user_id)
    _get_player(db, game_id, user_id)
    _require_turn(game, user_id)
    if _pile_count(db, game_id) == 0:
        raise GameError("nothing to continue: make a move", 409)
    if game.claim_rank_id is None:
        raise GameError("no claim to continue", 409)
    # продолжать есть смысл, только если дальше есть игрок с картами:
    # иначе решать придётся тому, у кого 0 карт, а он может лишь проверить
    others_with_cards = [
        p
        for p in _players_in_order(db, game_id)
        if p.status == "playing" and p.user_id != user_id and p.cards_count > 0
    ]
    if not others_with_cards:
        raise GameError("nobody else has cards to continue to: check instead", 409)
    _validate_cards_in_hand(db, game_id, user_id, card_ids)

    move = models.Move(
        game_id=game_id,
        user_id=user_id,
        type="continue",
        claim_rank_id=game.claim_rank_id,
        claim_size=len(card_ids),
    )
    db.add(move)
    db.flush()

    for card_id in card_ids:
        db.delete(db.get(models.Hand, (game_id, user_id, card_id)))
        db.add(models.PileCard(game_id=game_id, card_id=card_id, move_id=move.id))
    db.flush()

    # заявку продолжили: игроки с нулём карт, чей ход уже не последний,
    # выбывают немедленно. Их карты в стопке достанутся тому, кто её заберёт.
    # Ждать проверки остаётся только сделавший этот ход (если у него 0 карт).
    for player in _players_in_order(db, game.id):
        if player.status == "playing" and player.cards_count == 0 and player.user_id != user_id:
            player.status = "finished"
            _log(db, game_id, "player_out", user_id=player.user_id)

    _pass_turn(db, game, user_id)
    _log(
        db,
        game_id,
        "move_continued",
        user_id=user_id,
        claim_rank_id=game.claim_rank_id,
        claim_size=len(card_ids),
        card_ids=card_ids,
    )
    _sweep_zero_card_players(db, game)
    _maybe_finish(db, game)
    db.flush()
    return move


def check_bluff(db: Session, game_id: int, user_id: int) -> models.Move:
    """Проверка последнего хода. Стопка целиком уходит одной транзакцией."""
    game = _get_active_game(db, game_id, user_id)
    _get_player(db, game_id, user_id)
    _require_turn(game, user_id)
    if _pile_count(db, game_id) == 0:
        raise GameError("nothing to check", 409)

    last_move = (
        db.query(models.Move)
        .filter_by(game_id=game_id)
        .filter(models.Move.type.in_(["move", "continue"]))
        .order_by(models.Move.id.desc())
        .first()
    )
    claimed_cards = (
        db.query(models.Card)
        .join(models.PileCard, models.PileCard.card_id == models.Card.id)
        .filter(models.PileCard.move_id == last_move.id)
        .all()
    )
    truth = all(c.rank_id == last_move.claim_rank_id for c in claimed_cards)
    taker_id = user_id if truth else last_move.user_id

    # стопка целиком переходит к забирающему
    for pile_card in db.query(models.PileCard).filter_by(game_id=game_id).all():
        db.add(models.Hand(game_id=game_id, user_id=taker_id, card_id=pile_card.card_id))
        db.delete(pile_card)

    check = models.Move(
        game_id=game_id,
        user_id=user_id,
        type="check",
        claim_rank_id=last_move.claim_rank_id,
        claim_size=last_move.claim_size,
        result="truth" if truth else "lie",
    )
    db.add(check)
    db.flush()  # триггер: четвёрки у забирающего, счётчики, выбывшие

    game.claim_rank_id = None
    # сначала выбывают набравшие ноль, потом передаём ход.
    # иначе ход может достаться только что выбывшему
    _sweep_zero_card_players(db, game)
    _pass_turn(db, game, taker_id)
    _log(
        db,
        game_id,
        "bluff_checked",
        checker_id=user_id,
        author_id=last_move.user_id,
        result=check.result,
        taken_by=taker_id,
    )
    _maybe_finish(db, game)
    db.flush()
    return check


def leave_game(db: Session, game_id: int, user_id: int) -> None:
    """Досрочный выход: игрок проигрывает, а партия сразу завершается.

    Карты не удаляются и не перемещаются: они остаются в руке, стопке,
    прикупе или бите, поэтому раздача из 32 карт сохраняется.
    """
    game = _get_game(db, game_id)
    player = db.get(models.GamePlayer, (game_id, user_id))
    if player is None:
        raise GameError("not a player of this game", 404)
    if game.status == "finished":
        # партия кончилась: выходить не из чего, это не ошибка
        return
    _sync_presence(db, game, user_id)
    if game.status == "finished":
        # пока игрок отсутствовал, истёк срок и партия уже завершена
        db.commit()
        return
    if player.status != "playing":
        # уже выбывший победитель может просто закрыть экран, не меняя итог
        return

    player.status = "left"
    player.disconnected_at = None
    for other in _players_in_order(db, game.id):
        if other.status == "playing":
            other.status = "finished"
        other.disconnected_at = None
    _log(db, game_id, "player_left", user_id=user_id)
    _finish_game(db, game, user_id)
    db.flush()


def mark_disconnected(db: Session, game_id: int, user_id: int) -> None:
    """Запомнить время ухода со стола для 15-секундного возврата."""
    game = _get_game(db, game_id)
    if game.status != "active":
        return
    player = db.get(models.GamePlayer, (game_id, user_id))
    if player is None:
        raise GameError("not a player of this game", 404)
    _sync_presence(db, game)
    if game.status != "active" or player.status != "playing":
        return
    if player.disconnected_at is None:
        player.disconnected_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.flush()
