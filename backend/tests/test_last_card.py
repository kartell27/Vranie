import pytest
from sqlalchemy.orm import Session

from test_game import hand_cards, make_lobby_with_players, rank_of

from app import game_service as gs
from app import models


def _setup_last_card_scenario(db, seed: int):
    """Двое, у каждого по одной карте, ход у первого."""
    users, _, game = make_lobby_with_players(db, seed=seed)
    for u in users:
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        gp = db.get(models.GamePlayer, (game.id, u.id))
        gp.status = "playing"
    db.flush()
    deck = [c.id for c in db.query(models.Card).all() if c.id != game.trump_card_id]
    card_a, card_b = deck[0], deck[4]  # разные ранги
    db.add(models.Hand(game_id=game.id, user_id=users[0].id, card_id=card_a))
    db.add(models.Hand(game_id=game.id, user_id=users[1].id, card_id=card_b))
    db.flush()
    game.current_turn_user_id = users[0].id
    return users, game, card_a, card_b


def test_last_card_on_pile_stays_in_game_truth(db):
    """Последняя карта в стопке: игрок ещё не выбыл. Правда → стопку
    забирает проверяющий, игрок выбывает, проигравший это проверяющий."""
    users, game, card_a, _ = _setup_last_card_scenario(db, seed=12)
    gs.make_move(db, game.id, users[0].id, [card_a], rank_of(db, card_a))
    db.expire_all()

    gp0 = db.get(models.GamePlayer, (game.id, users[0].id))
    assert gp0.cards_count == 0
    assert gp0.status == "playing"  # карта в стопке, игрок ещё в игре
    assert game.status == "active"

    check = gs.check_bluff(db, game.id, users[1].id)
    assert check.result == "truth"
    db.expire_all()
    assert db.get(models.GamePlayer, (game.id, users[0].id)).status == "finished"
    assert db.get(models.GamePlayer, (game.id, users[1].id)).status == "playing"
    assert game.status == "finished"


def test_last_card_on_pile_stays_in_game_lie(db):
    """Ложь: игрок забирает стопку обратно и остаётся в игре."""
    users, game, card_a, card_b = _setup_last_card_scenario(db, seed=13)
    lie_rank = rank_of(db, card_b)  # заявляем ранг другой карты
    gs.make_move(db, game.id, users[0].id, [card_a], lie_rank)
    db.expire_all()
    assert db.get(models.GamePlayer, (game.id, users[0].id)).status == "playing"

    check = gs.check_bluff(db, game.id, users[1].id)
    assert check.result == "lie"
    db.expire_all()
    gp0 = db.get(models.GamePlayer, (game.id, users[0].id))
    assert gp0.status == "playing"
    assert len(hand_cards(db, game.id, users[0].id)) == 1
    assert game.status == "active"


def test_four_discard_ends_game_without_stuck(db):
    """Игрок выбыл четвёркой, партия завершается сразу, не зависая."""
    users, _, game = make_lobby_with_players(db, seed=14)
    for u in users:
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        gp = db.get(models.GamePlayer, (game.id, u.id))
        gp.status = "playing"
    db.flush()
    trump_rank = rank_of(db, game.trump_card_id)
    target_rank = 1 if trump_rank != 1 else 2
    four = [c.id for c in db.query(models.Card).filter_by(rank_id=target_rank).all()]
    card_b = next(
        c.id
        for c in db.query(models.Card).all()
        if c.id != game.trump_card_id and c.id not in four
    )
    # игрок A сразу получает четвёрку: триггер сбрасывает её, A выбывает
    for card_id in four:
        db.add(models.Hand(game_id=game.id, user_id=users[0].id, card_id=card_id))
    db.add(models.Hand(game_id=game.id, user_id=users[1].id, card_id=card_b))
    db.flush()
    db.expire_all()
    assert db.get(models.GamePlayer, (game.id, users[0].id)).status == "finished"

    # любой следующий ход должен завершить партию, а не завести в тупик
    game.current_turn_user_id = users[1].id
    gs.make_move(db, game.id, users[1].id, [card_b], rank_of(db, card_b))
    db.flush()
    db.expire_all()
    assert game.status == "finished"
    finished = [
        e for e in db.query(models.GameEvent).filter_by(game_id=game.id).all()
        if e.event_type == "game_finished"
    ]
    assert finished and finished[0].payload["loser_id"] == users[1].id


def test_cannot_continue_when_nobody_else_has_cards(db):
    """Двое, у одного последняя карта в стопке: второй может только проверить."""
    users, game, card_a, card_b = _setup_last_card_scenario(db, seed=15)
    gs.make_move(db, game.id, users[0].id, [card_a], rank_of(db, card_a))
    with pytest.raises(gs.GameError) as err:
        gs.continue_move(db, game.id, users[1].id, [card_b])
    assert err.value.status_code == 409
    check = gs.check_bluff(db, game.id, users[1].id)
    assert check.result == "truth"


def test_continue_allowed_when_third_player_has_cards(db):
    """Трое: третий с картами есть, продолжать разрешено."""
    users, _, game = make_lobby_with_players(db, count=3, seed=16)
    for u in users:
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        gp = db.get(models.GamePlayer, (game.id, u.id))
        gp.status = "playing"
    db.flush()
    deck = [c.id for c in db.query(models.Card).all() if c.id != game.trump_card_id]
    card_a, card_b, card_c = deck[0], deck[4], deck[8]  # разные ранги
    db.add(models.Hand(game_id=game.id, user_id=users[0].id, card_id=card_a))
    db.add(models.Hand(game_id=game.id, user_id=users[1].id, card_id=card_b))
    db.add(models.Hand(game_id=game.id, user_id=users[2].id, card_id=card_c))
    db.flush()
    # триггер мог выбыть игрока при массовом удалении рук выше, вернём статусы
    for u in users:
        db.get(models.GamePlayer, (game.id, u.id)).status = "playing"
    db.flush()
    game.current_turn_user_id = users[0].id

    gs.make_move(db, game.id, users[0].id, [card_a], rank_of(db, card_a))
    # у users[0] 0 карт в руке, но users[2] с картами есть, продолжение ок
    gs.continue_move(db, game.id, users[1].id, [card_b])
    db.expire_all()
    assert game.current_turn_user_id == users[2].id
