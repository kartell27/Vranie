"""Тесты этапа 6: наблюдатели, опросы «верю/не верю», совет друга.

Запуск внутри контейнера:
    docker compose exec backend pytest tests/test_social.py -q
"""

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app import game_service as gs
from app import models, social
from test_game import hand_cards, make_lobby_with_players, make_user, rank_of


def spectate(db, game_id, user):
    return social.spectate(game_id, db=db, user=user)


def test_spectate_join_and_list(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=3)
    watcher = make_user(db, "watcher")

    spectate(db, game.id, watcher)
    spectate(db, game.id, watcher)  # повторно, идемпотентно, не падает

    games = social.list_active_games(db=db, user=watcher)
    row = next(g for g in games if g["id"] == game.id)
    assert row["you_spectate"] is True
    assert row["spectators_count"] == 1
    assert len(row["players"]) == 2

    social.stop_spectate(game.id, db=db, user=watcher)
    games = social.list_active_games(db=db, user=watcher)
    row = next(g for g in games if g["id"] == game.id)
    assert row["you_spectate"] is False


def test_player_cannot_spectate(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=4)
    with pytest.raises(HTTPException) as err:
        spectate(db, game.id, users[0])
    assert err.value.status_code == 409


def _move_first(db, users, game):
    """Первый игрок ходит одной картой, в стопке появляются карты."""
    card = hand_cards(db, game.id, users[0].id)[0]
    game.current_turn_user_id = users[0].id
    gs.make_move(db, game.id, users[0].id, [card], rank_of(db, card))
    return card


def test_poll_lifecycle(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=5)
    watcher = make_user(db, "watcher")
    spectate(db, game.id, watcher)
    _move_first(db, users, game)

    poll = social.create_poll(game.id, db=db, user=users[1])
    assert poll["status"] == "open"

    # вторая подсказка того же игрока, отказ
    with pytest.raises(HTTPException) as err:
        social.create_poll(game.id, db=db, user=users[1])
    assert err.value.status_code == 409

    # голосовать может только зритель
    with pytest.raises(HTTPException) as err:
        social.vote(game.id, poll["id"], social.VoteRequest(believe=True), db=db, user=users[0])
    assert err.value.status_code == 409

    social.vote(game.id, poll["id"], social.VoteRequest(believe=True), db=db, user=watcher)
    current = social.current_poll(game.id, db=db, user=users[1])
    assert current["status"] == "closed"  # все зрители проголосовали
    assert current["believe"] == 1 and current["not_believe"] == 0

    # в закрытый опрос не голосуем
    other = make_user(db, "late")
    spectate(db, game.id, other)
    with pytest.raises(HTTPException) as err:
        social.vote(game.id, poll["id"], social.VoteRequest(believe=False), db=db, user=other)
    assert err.value.status_code == 409


def test_poll_requires_at_least_one_spectator(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=5)
    _move_first(db, users, game)

    # Наблюдателей нет — спрашивать некого.
    with pytest.raises(HTTPException) as err:
        social.create_poll(game.id, db=db, user=users[1])
    assert err.value.status_code == 409
    assert "no spectators" in err.value.detail

    # Как только появился хотя бы один наблюдатель, опрос доступен.
    watcher = make_user(db, "watcher")
    spectate(db, game.id, watcher)
    poll = social.create_poll(game.id, db=db, user=users[1])
    assert poll["status"] == "open"


def test_poll_requires_turn_and_cards(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=6)
    game.current_turn_user_id = users[0].id

    # стопка пуста, спрашивать не о чем
    with pytest.raises(HTTPException) as err:
        social.create_poll(game.id, db=db, user=users[0])
    assert err.value.status_code == 409

    _move_first(db, users, game)
    # сейчас ход у users[1], users[0] спрашивать не может
    with pytest.raises(HTTPException) as err:
        social.create_poll(game.id, db=db, user=users[0])
    assert err.value.status_code == 409


def test_poll_closes_by_timeout(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=7)
    spectate(db, game.id, make_user(db, "watcher"))
    _move_first(db, users, game)

    poll = social.create_poll(game.id, db=db, user=users[1])
    row = db.get(models.Poll, poll["id"])
    row.created_at = datetime.now() - timedelta(seconds=30)
    db.flush()

    current = social.current_poll(game.id, db=db, user=users[1])
    assert current["status"] == "closed"


def test_friend_hint_flow(db):
    from app import games as games_module

    users, _, game = make_lobby_with_players(db, count=2, seed=8)
    friend = make_user(db, "friend")
    _move_first(db, users, game)

    state = games_module.get_state(game.id, db=db, user=users[0])
    assert state["hints"] == {"poll_used": False, "friend_used": False}

    # не свой ход: спросить друга нельзя (после хода первого ход у users[1])
    with pytest.raises(HTTPException) as err:
        social.ask_friend(game.id, social.AskRequest(username=friend.username), db=db, user=users[0])
    assert err.value.status_code == 409

    # несуществующий друг
    with pytest.raises(HTTPException) as err:
        social.ask_friend(game.id, social.AskRequest(username="nobody_xyz"), db=db, user=users[1])
    assert err.value.status_code == 404

    result = social.ask_friend(game.id, social.AskRequest(username=friend.username), db=db, user=users[1])
    assert result["friend"] == friend.username

    # Запрос сразу виден за игровым столом, даже пока друг не ответил.
    state = games_module.get_state(game.id, db=db, user=users[1])
    assert state["friend_hint"] == {
        "to": friend.username,
        "answered": False,
        "reply": None,
    }

    # второй раз ту же подсказку, отказ
    with pytest.raises(HTTPException) as err:
        social.ask_friend(game.id, social.AskRequest(username=friend.username), db=db, user=users[1])
    assert err.value.status_code == 409

    # входящие у друга: есть запрос, не отвечен
    inbox = social.inbox(db=db, user=friend)
    request = next(m for m in inbox if m["kind"] == "hint_request")
    assert request["answered"] is False

    # друг отвечает «не верю»
    social.reply(request["id"], social.ReplyRequest(believe=False), db=db, user=friend)

    # повторный ответ, отказ
    with pytest.raises(HTTPException) as err:
        social.reply(request["id"], social.ReplyRequest(believe=True), db=db, user=friend)
    assert err.value.status_code == 409

    # ответ пришёл спрашивавшему
    inbox = social.inbox(db=db, user=users[1])
    answer = next(m for m in inbox if m["kind"] == "hint_reply")
    assert answer["body"] == "не верю"

    # Флаг подсказки и сам ответ друга видны в состоянии партии.
    state = games_module.get_state(game.id, db=db, user=users[1])
    assert state["hints"]["friend_used"] is True
    assert state["friend_hint"] == {
        "to": friend.username,
        "answered": True,
        "reply": "не верю",
    }


def test_friend_hint_requires_pending_claim(db):
    users, _, game = make_lobby_with_players(db, count=2, seed=8)
    friend = make_user(db, "friend")
    game.current_turn_user_id = users[0].id

    with pytest.raises(HTTPException) as err:
        social.ask_friend(game.id, social.AskRequest(username=friend.username), db=db, user=users[0])
    assert err.value.status_code == 409
    assert "pile is empty" in err.value.detail
