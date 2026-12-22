"""Модели базы данных: каждый класс это одна таблица."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# ---------- Справочники карт ----------

class Suit(Base):
    __tablename__ = "suits"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(20), unique=True)  # hearts, spades...


class Rank(Base):
    __tablename__ = "ranks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(5), unique=True)  # 7, 8, ..., A


class Card(Base):
    """Одна из 32 карт колоды."""

    __tablename__ = "cards"
    __table_args__ = (UniqueConstraint("rank_id", "suit_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    rank_id: Mapped[int] = mapped_column(ForeignKey("ranks.id"))
    suit_id: Mapped[int] = mapped_column(ForeignKey("suits.id"))


# ---------- Пользователи ----------

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    rating: Mapped[int] = mapped_column(Integer, default=1000)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(255))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------- Лобби ----------

class Lobby(Base):
    __tablename__ = "lobbies"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'in_game', 'closed')", name="ck_lobby_status"),
        CheckConstraint("max_players >= 2", name="ck_lobby_max_players"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    max_players: Mapped[int] = mapped_column(Integer, default=6)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class LobbyPlayer(Base):
    __tablename__ = "lobby_players"

    lobby_id: Mapped[int] = mapped_column(ForeignKey("lobbies.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    is_ready: Mapped[bool] = mapped_column(Boolean, default=False)


class ChatMessage(Base):
    """Сообщения общего чата лобби и чата партии."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    lobby_id: Mapped[int | None] = mapped_column(ForeignKey("lobbies.id", ondelete="CASCADE"))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# ---------- Партии ----------

class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'finished')", name="ck_game_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lobby_id: Mapped[int] = mapped_column(ForeignKey("lobbies.id"))
    status: Mapped[str] = mapped_column(String(20), default="active")
    # карта в прикупе, её никто не видит
    trump_card_id: Mapped[int | None] = mapped_column(ForeignKey("cards.id"))
    # кто ходит сейчас и какой ранг последний заявлен
    current_turn_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    claim_rank_id: Mapped[int | None] = mapped_column(ForeignKey("ranks.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class GamePlayer(Base):
    __tablename__ = "game_players"
    __table_args__ = (
        CheckConstraint("status IN ('playing', 'finished', 'left')", name="ck_game_player_status"),
        CheckConstraint("cards_count >= 0", name="ck_game_player_cards_count"),
    )

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)  # порядок хода по кругу
    cards_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="playing")
    # по одной подсказке каждого вида на партию
    hint_poll_used: Mapped[bool] = mapped_column(Boolean, default=False)
    hint_friend_used: Mapped[bool] = mapped_column(Boolean, default=False)
    # время ухода со стола; NULL у активно присутствующего игрока
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime)


class Hand(Base):
    """Карты на руках: видит только сервер."""

    __tablename__ = "hands"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id"), primary_key=True)


class Move(Base):
    __tablename__ = "moves"
    __table_args__ = (
        CheckConstraint("type IN ('move', 'continue', 'check')", name="ck_move_type"),
        CheckConstraint("claim_size BETWEEN 1 AND 3", name="ck_move_claim_size"),
        CheckConstraint("result IN ('truth', 'lie') OR result IS NULL", name="ck_move_result"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    type: Mapped[str] = mapped_column(String(20))
    claim_rank_id: Mapped[int | None] = mapped_column(ForeignKey("ranks.id"))
    claim_size: Mapped[int] = mapped_column(Integer)  # сколько карт заявлено
    result: Mapped[str | None] = mapped_column(String(10))  # заполняется после проверки
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PileCard(Base):
    """Карты в стопке на столе."""

    __tablename__ = "pile_cards"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id"))
    move_id: Mapped[int] = mapped_column(ForeignKey("moves.id", ondelete="CASCADE"))
    face_down: Mapped[bool] = mapped_column(Boolean, default=True)


class GameEvent(Base):
    """Журнал событий партии: по нему восстанавливается реплей."""

    __tablename__ = "game_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# ---------- Подсказки, сообщения, зрители ----------

class Poll(Base):
    """Голосование «верю/не верю» среди зрителей."""

    __tablename__ = "polls"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'closed')", name="ck_poll_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    asker_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PollVote(Base):
    __tablename__ = "poll_votes"

    poll_id: Mapped[int] = mapped_column(ForeignKey("polls.id", ondelete="CASCADE"), primary_key=True)
    voter_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    believe: Mapped[bool] = mapped_column(Boolean)  # True = «верю», False = «не верю»


class Message(Base):
    """Личные сообщения, включая запрос совета у друга."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("kind IN ('hint_request', 'hint_reply', 'plain')", name="ck_message_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    receiver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), default="plain")
    body: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Spectator(Base):
    __tablename__ = "spectators"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# ---------- Рейтинг и статистика ----------

class RatingHistory(Base):
    __tablename__ = "rating_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    rating_before: Mapped[int] = mapped_column(Integer)
    rating_after: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class UserStats(Base):
    __tablename__ = "user_stats"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    games_played: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    bluffs_success: Mapped[int] = mapped_column(Integer, default=0)
    bluffs_caught: Mapped[int] = mapped_column(Integer, default=0)


class DiscardedCard(Base):
    """Карты в бите: вышли из игры (в том числе сброшенные четвёрки)."""

    __tablename__ = "discarded_cards"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id"), primary_key=True)
