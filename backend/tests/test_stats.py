"""Тесты этапа 7: рейтинг ELO процедурой, статистика, представления, реплей.

Запуск внутри контейнера:
    docker compose exec backend pytest tests/test_stats.py -q
"""

from sqlalchemy import text

from app import models
from app.game_service import make_move, check_bluff
from test_game import hand_cards, make_lobby_with_players, rank_of
from test_last_card import _setup_last_card_scenario
import app.game_service as gs


def _ratings(db, users):
    return {u.username: db.get(models.User, u.id).rating for u in users}


def test_rating_recalc_after_finish(db):
    """Партия доиграна: процедура пересчитала рейтинг и статистику."""
    users, game, card_a, card_b = _setup_last_card_scenario(db, seed=21)
    before = _ratings(db, users)

    # ход с последней картой и проверка «правда»: партия завершается
    make_move(db, game.id, users[0].id, [card_a], rank_of(db, card_a))
    check_bluff(db, game.id, users[1].id)
    db.flush()
    db.expire_all()  # процедура меняла рейтинг напрямую в БД, кеш сессии протух
    assert game.status == "finished"

    # рейтинг: у обоих запись в истории, выбывший выиграл очки
    history = (
        db.query(models.RatingHistory).filter_by(game_id=game.id).all()
    )
    assert len(history) == 2
    winner_row = next(h for h in history if h.user_id == users[0].id)
    loser_row = next(h for h in history if h.user_id == users[1].id)
    assert winner_row.rating_after > winner_row.rating_before
    assert loser_row.rating_after < loser_row.rating_before
    after = _ratings(db, users)
    assert after[users[0].username] == winner_row.rating_after
    assert after[users[1].username] == loser_row.rating_before - 16  # 0.5? нет: 2 игрока, победа 1.0
    assert after[users[0].username] > before[users[0].username]
    assert after[users[1].username] < before[users[1].username]

    # В профиле изменение показано явно; это разность сохранённых значений.
    from app.stats import my_stats

    profile = my_stats(db=db, user=db.get(models.User, users[0].id))
    assert profile["rating_history"][0]["delta"] == winner_row.rating_after - winner_row.rating_before
    assert profile["rating_history"][0]["delta"] == 16

    # статистика
    for u in users:
        stats = db.get(models.UserStats, u.id)
        assert stats.games_played == 1
        assert stats.wins == (1 if u.id == users[0].id else 0)
        assert stats.losses == (1 if u.id == users[1].id else 0)

    # повторный вызов процедуры ничего не меняет (идемпотентность)
    db.execute(text("CALL recalc_ratings(:gid)"), {"gid": game.id})
    db.flush()
    assert _ratings(db, users) == after
    assert db.query(models.RatingHistory).filter_by(game_id=game.id).count() == 2


def _rig_hands(db, users, game, cards_by_user: list[list[int]]):
    """Раздать конкретные карты: стереть раздачу, выдать указанные.

    Позиции выставляются по порядку массива users, тогда очередь
    ходит строго users[0] → users[1] → ... и сценарии предсказуемы.
    """
    for i, u in enumerate(users):
        for h in db.query(models.Hand).filter_by(game_id=game.id, user_id=u.id).all():
            db.delete(h)
        gp = db.get(models.GamePlayer, (game.id, u.id))
        gp.status = "playing"
        gp.position = i
    db.flush()
    for u, ids in zip(users, cards_by_user):
        for cid in ids:
            db.add(models.Hand(game_id=game.id, user_id=u.id, card_id=cid))
    db.flush()


def _cards_of_rank(db, exclude: set[int], rank_id: int, n: int) -> list[int]:
    return [
        c.id
        for c in db.query(models.Card).filter_by(rank_id=rank_id).order_by(models.Card.id)
        if c.id not in exclude
    ][:n]


def test_caught_bluff_counted(db):
    """Пойманный блеф: C соврал в продолжении, проверка вскрыла враньё."""
    import app.game_service as gs

    users, _, game = make_lobby_with_players(db, count=3, seed=25)
    trump = {game.trump_card_id}
    aces = _cards_of_rank(db, trump, 1, 2)   # честные карты A и B
    extra = _cards_of_rank(db, trump | set(aces), 3, 1)  # запасная карта B
    other = _cards_of_rank(db, trump | set(aces) | set(extra), 2, 1)  # враньё C
    _rig_hands(db, users, game, [[aces[0]], [aces[1], extra[0]], [other[0]]])
    game.current_turn_user_id = users[0].id

    gs.make_move(db, game.id, users[0].id, [aces[0]], 1)   # A честно
    gs.continue_move(db, game.id, users[1].id, [aces[1]])  # B честно, A выбывает
    gs.continue_move(db, game.id, users[2].id, [other[0]]) # C блефует
    check = gs.check_bluff(db, game.id, users[1].id)       # B проверяет C: враньё
    db.flush()
    assert check.result == "lie"
    # стопку забрал C (3 карты), B и C продолжают партию
    assert game.status == "active"

    # B честно ходит последней картой, C проверяет: правда → забирает стопку,
    # B выбывает, один C с картами остаётся, он проиграл, партия завершена
    gs.make_move(db, game.id, users[1].id, [extra[0]], 3)
    check2 = gs.check_bluff(db, game.id, users[2].id)
    db.flush()
    assert check2.result == "truth"
    assert game.status == "finished"

    stats_c = db.get(models.UserStats, users[2].id)
    assert stats_c.bluffs_caught == 1 and stats_c.bluffs_success == 0
    assert db.get(models.UserStats, users[0].id).bluffs_caught == 0


def test_unchecked_bluff_counted_success(db):
    """Непроверенный блеф игрока, чей ход продолжили, успешный."""
    import app.game_service as gs

    users, _, game = make_lobby_with_players(db, count=3, seed=26)
    trump = {game.trump_card_id}
    aces = _cards_of_rank(db, trump, 1, 2)   # честные продолжения B и C
    other = _cards_of_rank(db, trump | set(aces), 2, 2)  # карты-вранья для A и запас B
    _rig_hands(db, users, game, [[other[0]], [aces[0], other[1]], [aces[1]]])
    game.current_turn_user_id = users[0].id

    gs.make_move(db, game.id, users[0].id, [other[0]], 1)      # A блефует
    gs.continue_move(db, game.id, users[1].id, [aces[0]])       # B честно продолжает, A выбывает
    gs.continue_move(db, game.id, users[2].id, [aces[1]])       # C честно продолжает
    check = gs.check_bluff(db, game.id, users[1].id)            # B проверяет C: правда
    db.flush()
    assert check.result == "truth"
    assert game.status == "finished"  # C с нулём выбыл, B один, он проиграл

    stats_a = db.get(models.UserStats, users[0].id)
    assert stats_a.bluffs_success == 1 and stats_a.bluffs_caught == 0
    # честные игроки без блефов
    assert db.get(models.UserStats, users[1].id).bluffs_success == 0
    assert db.get(models.UserStats, users[2].id).bluffs_success == 0


def test_leaderboard_and_bluff_views(db):
    """Представления отдают строки с нужными колонками."""
    users, game, card_a, _ = _setup_last_card_scenario(db, seed=23)
    make_move(db, game.id, users[0].id, [card_a], rank_of(db, card_a))
    check_bluff(db, game.id, users[1].id)
    db.flush()

    board = db.execute(text("SELECT * FROM leaderboard")).mappings().all()
    names = {r["username"] for r in board}
    assert names >= {u.username for u in users}
    row = next(r for r in board if r["username"] == users[0].username)
    assert row["wins"] == 1 and row["games_played"] == 1

    bluff = db.execute(text("SELECT * FROM bluff_stats_view")).mappings().all()
    brow = next(r for r in bluff if r["username"] == users[0].username)
    assert brow["total_bluffs"] == 0  # честная партия, блефов не было


def test_replay_from_moves(db):
    """Реплей восстанавливает ходы по записям в базе."""
    from app.stats import replay

    users, _, game = make_lobby_with_players(db, count=2, seed=24)
    a_cards = hand_cards(db, game.id, users[0].id)
    b_cards = hand_cards(db, game.id, users[1].id)
    game.current_turn_user_id = users[0].id
    make_move(db, game.id, users[0].id, a_cards[:2], rank_of(db, a_cards[0]))
    gs.continue_move(db, game.id, users[1].id, b_cards[:1])
    check_bluff(db, game.id, users[0].id)
    db.flush()

    data = replay(game.id, db=db, user=users[0])
    assert len(data["moves"]) == 3
    first, second, third = data["moves"]
    assert first["type"] == "move" and first["username"] == users[0].username
    assert len(first["cards"]) == 2
    assert second["type"] == "continue" and len(second["cards"]) == 1
    assert third["type"] == "check" and third["result"] in ("truth", "lie")
