"""Тесты игрового ядра «Враньё».

Запуск внутри контейнера:
    docker compose exec backend pytest tests/ -q

Каждый тест работает в транзакции, которая откатывается после теста,
поэтому база остаётся чистой. Ядро не делает commit сам.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import game_service as gs
from app import models
from app.db import engine


def make_user(db: Session, name: str) -> models.User:
    user = models.User(
        username=f"{name}_{uuid.uuid4().hex[:8]}",
        password_hash="test-hash",  # тестам пароль не нужен
    )
    db.add(user)
    db.flush()
    return user


def make_lobby_with_players(db: Session, count: int = 2, seed: int = 42):
    """Лобби с count игроками и начатая партия."""
    owner = make_user(db, "owner")
    lobby = models.Lobby(owner_id=owner.id, max_players=8)
    db.add(lobby)
    db.flush()
    db.add(models.LobbyPlayer(lobby_id=lobby.id, user_id=owner.id, is_ready=True))
    users = [owner]
    for i in range(count - 1):
        user = make_user(db, f"player{i}")
        db.add(models.LobbyPlayer(lobby_id=lobby.id, user_id=user.id, is_ready=True))
        users.append(user)
    db.flush()
    game = gs.start_game(db, lobby.id, seed=seed)
    return users, lobby, game


def hand_cards(db: Session, game_id: int, user_id: int) -> list[int]:
    return [h.card_id for h in db.query(models.Hand).filter_by(game_id=game_id, user_id=user_id).all()]


def cards_by_rank(db: Session, card_ids: list[int]) -> dict[int, list[int]]:
    rows = db.query(models.Card).filter(models.Card.id.in_(card_ids)).all()
    result: dict[int, list[int]] = {}
    for card in rows:
        result.setdefault(card.rank_id, []).append(card.id)
    return result


def rank_of(db: Session, card_id: int) -> int:
    return db.get(models.Card, card_id).rank_id


def test_deal(db):
    """Раздача: 31 карта на руках, одна в прикупе, все 32 различны."""
    users, lobby, game = make_lobby_with_players(db, count=2, seed=1)
    on_hands = db.query(func.count()).select_from(models.Hand).filter_by(game_id=game.id).scalar()
    assert on_hands == 31
    assert game.trump_card_id is not None
    all_cards = hand_cards(db, game.id, users[0].id) + hand_cards(db, game.id, users[1].id)
    assert game.trump_card_id not in all_cards
    assert len(set(all_cards)) == 31
    assert game.status == "active"
    assert game.current_turn_user_id in [u.id for u in users]
    assert lobby.status == "in_game"


def test_move_requires_turn(db):
    """Ходить не в свою очередь нельзя."""
    users, _, game = make_lobby_with_players(db, seed=2)
    not_turn = [u for u in users if u.id != game.current_turn_user_id][0]
    card = hand_cards(db, game.id, not_turn.id)[0]
    with pytest.raises(gs.GameError) as err:
        gs.make_move(db, game.id, not_turn.id, [card], rank_of(db, card))
    assert err.value.status_code == 409


def test_move_validation(db):
    """Размер заявки 1–3, только свои карты, без дублей, ранг существует."""
    users, _, game = make_lobby_with_players(db, seed=3)
    turn_id = game.current_turn_user_id
    cards = hand_cards(db, game.id, turn_id)
    other_card = [c for u in users if u.id != turn_id for c in hand_cards(db, game.id, u.id)][0]
    with pytest.raises(gs.GameError):
        gs.make_move(db, game.id, turn_id, cards[:4], rank_of(db, cards[0]))
    with pytest.raises(gs.GameError):
        gs.make_move(db, game.id, turn_id, [cards[0], cards[0]], rank_of(db, cards[0]))
    with pytest.raises(gs.GameError):
        gs.make_move(db, game.id, turn_id, [other_card], rank_of(db, other_card))
    with pytest.raises(gs.GameError):
        gs.make_move(db, game.id, turn_id, [cards[0]], 999)


def test_fresh_move_only_on_empty_pile(db):
    """Свежая заявка только на пустой стопке, иначе продолжить или проверить."""
    users, _, game = make_lobby_with_players(db, seed=4)
    first_id = game.current_turn_user_id
    second_id = [u.id for u in users if u.id != first_id][0]
    card = hand_cards(db, game.id, first_id)[0]
    gs.make_move(db, game.id, first_id, [card], rank_of(db, card))
    with pytest.raises(gs.GameError) as err:
        gs.make_move(db, game.id, second_id, [hand_cards(db, game.id, second_id)[0]], 1)
    assert err.value.status_code == 409
    # продолжение той же заявки разрешено
    gs.continue_move(db, game.id, second_id, [hand_cards(db, game.id, second_id)[0]])
    assert game_service_pile_count(db, game.id) == 2


def game_service_pile_count(db, game_id):
    return gs._pile_count(db, game_id)


def test_check_truth(db):
    """Все карты совпали с заявкой: стопку забирает проверяющий."""
    users, _, game = make_lobby_with_players(db, seed=5)
    first_id = game.current_turn_user_id
    second_id = [u.id for u in users if u.id != first_id][0]
    hand = hand_cards(db, game.id, first_id)
    by_rank = cards_by_rank(db, hand)
    b_by_rank = cards_by_rank(db, hand_cards(db, game.id, second_id))
    # ранг, у которого у проверяющего не больше двух карт,
    # чтобы взятие стопки не собрало ему четвёрку
    rank_id = next(r for r in by_rank if len(b_by_rank.get(r, [])) <= 2)
    cards = by_rank[rank_id]
    before = len(hand_cards(db, game.id, second_id))

    gs.make_move(db, game.id, first_id, cards[:1], rank_id)
    check = gs.check_bluff(db, game.id, second_id)

    assert check.result == "truth"
    assert gs._pile_count(db, game.id) == 0
    assert len(hand_cards(db, game.id, second_id)) == before + 1
    assert game.current_turn_user_id == first_id  # ход после забирающего


def test_check_lie(db):
    """Хоть одна карта не совпала: стопку забирает совравший."""
    users, _, game = make_lobby_with_players(db, seed=6)
    first_id = game.current_turn_user_id
    second_id = [u.id for u in users if u.id != first_id][0]
    by_rank = cards_by_rank(db, hand_cards(db, game.id, first_id))
    ranks = list(by_rank.keys())
    real_rank = ranks[0]
    other_rank = ranks[1]
    # заявляем один ранг, кладём карту другого ранга
    card_to_lie = by_rank[other_rank][0]

    before = len(hand_cards(db, game.id, first_id))
    gs.make_move(db, game.id, first_id, [card_to_lie], real_rank)
    check = gs.check_bluff(db, game.id, second_id)

    # совравший положил карту в стопку и забрал её обратно: итог без изменений
    assert check.result == "lie"
    assert gs._pile_count(db, game.id) == 0
    assert len(hand_cards(db, game.id, first_id)) == before
    assert game.current_turn_user_id == second_id  # ход после забирающего


def test_check_requires_pile(db):
    """Проверять на пустом столе нельзя."""
    users, _, game = make_lobby_with_players(db, seed=7)
    with pytest.raises(gs.GameError):
        gs.check_bluff(db, game.id, game.current_turn_user_id)


def test_four_discard_trigger(db):
    """Триггер сам сбрасывает четвёрку и фиксирует выбывшего без карт."""
    users, _, game = make_lobby_with_players(db, seed=8)
    player = users[0]
    # очищаем руки и статусы, раздаём заново под сценарий
    for u in users:
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        u_gp = db.get(models.GamePlayer, (game.id, u.id))
        u_gp.status = "playing"
    db.flush()
    # B получает одну карту, A получает четыре одного ранга (не прикуп)
    trump_rank = rank_of(db, game.trump_card_id)
    target_rank = 1 if trump_rank != 1 else 2
    four = [c.id for c in db.query(models.Card).filter_by(rank_id=target_rank).all()]
    any_card = next(
        c.id
        for c in db.query(models.Card).all()
        if c.id != game.trump_card_id and c.id not in four
    )

    db.add(models.Hand(game_id=game.id, user_id=users[1].id, card_id=any_card))
    for card_id in four:
        if card_id != any_card:
            db.add(models.Hand(game_id=game.id, user_id=player.id, card_id=card_id))
    db.flush()

    db.expire_all()
    assert len(hand_cards(db, game.id, player.id)) == 0
    discarded_ids = {
        c for c, in db.query(models.DiscardedCard.card_id).filter_by(game_id=game.id).all()
    }
    assert set(four) <= discarded_ids
    assert db.get(models.GamePlayer, (game.id, player.id)).status == "finished"
    assert db.get(models.GamePlayer, (game.id, player.id)).cards_count == 0
    events = [e.event_type for e in db.query(models.GameEvent).filter_by(game_id=game.id).all()]
    assert "four_discarded" in events
    assert "player_out" in events


def test_two_players_end(db):
    """Двое: один выбыл с нулём карт, партия кончилась, второй проиграл."""
    users, _, game = make_lobby_with_players(db, seed=9)
    # очищаем руки и статусы, даём одному четвёрку, второму одну карту
    for u in users:
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        u_gp = db.get(models.GamePlayer, (game.id, u.id))
        u_gp.status = "playing"
    db.flush()
    trump_rank = rank_of(db, game.trump_card_id)
    target_rank = 1 if trump_rank != 1 else 2
    four = [c.id for c in db.query(models.Card).filter_by(rank_id=target_rank).all()]
    other = [c.id for c in db.query(models.Card).all() if c.id != game.trump_card_id and c.id not in four][0]

    db.add(models.Hand(game_id=game.id, user_id=users[1].id, card_id=other))
    for card_id in four:
        db.add(models.Hand(game_id=game.id, user_id=users[0].id, card_id=card_id))
    db.flush()
    gs._maybe_finish(db, game)
    db.flush()

    db.expire_all()
    assert game.status == "finished"
    finished = [e for e in db.query(models.GameEvent).filter_by(game_id=game.id).all() if e.event_type == "game_finished"]
    assert len(finished) == 1
    assert finished[0].payload["loser_id"] == users[1].id


def test_leave_game(db):
    """Досрочный выход: вышедший проигрывает, партия кончается, карты остаются."""
    users, _, game = make_lobby_with_players(db, seed=10)
    other_cards = hand_cards(db, game.id, users[1].id)
    leaver_cards = hand_cards(db, game.id, users[0].id)
    discarded_before = {
        c for c, in db.query(models.DiscardedCard.card_id).filter_by(game_id=game.id).all()
    }
    gs.leave_game(db, game.id, users[0].id)
    db.flush()

    db.expire_all()
    assert db.get(models.GamePlayer, (game.id, users[0].id)).status == "left"
    assert db.get(models.GamePlayer, (game.id, users[1].id)).status == "finished"
    assert hand_cards(db, game.id, users[0].id) == leaver_cards
    assert hand_cards(db, game.id, users[1].id) == other_cards
    discarded_after = {
        c for c, in db.query(models.DiscardedCard.card_id).filter_by(game_id=game.id).all()
    }
    assert discarded_after == discarded_before  # выход не отправляет карты в биту
    assert game.status == "finished"
    events = db.query(models.GameEvent).filter_by(game_id=game.id).order_by(models.GameEvent.id).all()
    assert {"player_left", "game_finished"} <= {e.event_type for e in events}
    finished = next(e for e in events if e.event_type == "game_finished")
    assert finished.payload["loser_id"] == users[0].id

    # Карты остались на руках и в прикупе: 32 карты никуда не исчезли.
    total = (
        db.query(func.count()).select_from(models.Hand).filter_by(game_id=game.id).scalar()
        + db.query(func.count()).select_from(models.PileCard).filter_by(game_id=game.id).scalar()
        + db.query(func.count()).select_from(models.DiscardedCard).filter_by(game_id=game.id).scalar()
        + (1 if db.get(models.Game, game.id).trump_card_id is not None else 0)
    )
    assert total == 32

    # Вышедший — единственный проигравший; остальные получают победу и рейтинг.
    db.expire_all()
    leaver = db.get(models.User, users[0].id)
    winner = db.get(models.User, users[1].id)
    assert leaver.rating < 1000 and winner.rating > 1000
    assert db.get(models.UserStats, leaver.id).losses == 1
    assert db.get(models.UserStats, leaver.id).wins == 0
    assert db.get(models.UserStats, winner.id).wins == 1
    assert db.get(models.UserStats, winner.id).losses == 0


def test_disconnect_allows_return_within_grace(db):
    """После перезагрузки игрок возвращается за 15 секунд, партия продолжается."""
    from app import games as games_module

    users, _, game = make_lobby_with_players(db, seed=10)
    gs.mark_disconnected(db, game.id, users[0].id)
    db.expire_all()
    player = db.get(models.GamePlayer, (game.id, users[0].id))
    assert player.disconnected_at is not None and player.status == "playing"

    state = games_module.get_state(game.id, db=db, user=users[0])
    assert state["status"] == "active"
    db.expire_all()
    assert db.get(models.GamePlayer, (game.id, users[0].id)).disconnected_at is None
    assert db.get(models.GamePlayer, (game.id, users[0].id)).status == "playing"


def test_disconnect_timeout_finishes_game(db):
    """Не вернувшийся за 15 секунд игрок проигрывает, партия завершается."""
    from app import games as games_module

    users, _, game = make_lobby_with_players(db, seed=10)
    gs.mark_disconnected(db, game.id, users[0].id)
    player = db.get(models.GamePlayer, (game.id, users[0].id))
    player.disconnected_at = (
        datetime.now(timezone.utc).replace(tzinfo=None)
        - gs.RECONNECT_GRACE
        - timedelta(seconds=1)
    )
    db.flush()

    state = games_module.get_state(game.id, db=db, user=users[0])
    assert state["status"] == "finished"
    assert state["loser"] == users[0].username
    statuses = {p["username"]: p["status"] for p in state["players"]}
    assert statuses == {users[0].username: "left", users[1].username: "finished"}
    assert any("не вернулся за 15 секунд" in line for line in state["log"])

    db.expire_all()
    assert db.get(models.UserStats, users[0].id).losses == 1
    assert db.get(models.UserStats, users[1].id).wins == 1
    # Все карты остались на местах: выход по таймауту не удаляет раздачу.
    assert (
        db.query(func.count()).select_from(models.Hand).filter_by(game_id=game.id).scalar()
        + db.query(func.count()).select_from(models.PileCard).filter_by(game_id=game.id).scalar()
        + db.query(func.count()).select_from(models.DiscardedCard).filter_by(game_id=game.id).scalar()
        + 1
    ) == 32


def test_moves_forbidden_after_finish(db):
    """После завершения партии ходы невозможны."""
    users, _, game = make_lobby_with_players(db, seed=11)
    gs.leave_game(db, game.id, users[0].id)
    with pytest.raises(gs.GameError) as err:
        gs.make_move(db, game.id, users[1].id, hand_cards(db, game.id, users[1].id)[:1], 1)
    assert err.value.status_code == 409


def test_leave_after_finish_is_noop(db):
    """После завершения партии выход не ошибка: кнопка "выйти" просто закрывает экран."""
    users, _, game = make_lobby_with_players(db, seed=21)
    gs.leave_game(db, game.id, users[0].id)
    db.flush()
    db.expire_all()
    assert game.status == "finished"
    # второй игрок выходит после конца партии, это не должно падать
    gs.leave_game(db, game.id, users[1].id)
    db.flush()


def test_state_log_shows_moves(db):
    """Живой лог партии: ходы видны, реальные карты не раскрываются."""
    from app import games as games_module

    users, _, game = make_lobby_with_players(db, seed=22)
    game.current_turn_user_id = users[0].id
    card = hand_cards(db, game.id, users[0].id)[0]
    gs.make_move(db, game.id, users[0].id, [card], rank_of(db, card))
    db.flush()

    state = games_module.get_state(game.id, db=db, user=users[0])
    last = state["log"][-1]
    assert users[0].username in last
    assert "заявил 1 карт" in last
