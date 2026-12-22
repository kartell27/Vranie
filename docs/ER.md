# ER-диаграмма

Нотация Mermaid: `||` — один, `|o`/`o|` — ноль или один, `|{`/`}o` — один
или много / ноль или много.

```mermaid
erDiagram
    USER ||--o{ REFRESH_TOKEN : "сессии"
    USER ||--o{ LOBBY : "владеет"
    LOBBY ||--o{ LOBBY_PLAYER : "состав"
    USER ||--o{ LOBBY_PLAYER : "вступает"
    LOBBY ||--o{ CHAT_MESSAGE : "чат"
    USER ||--o{ CHAT_MESSAGE : "пишет"
    LOBBY ||--o| GAME : "порождает"
    GAME }o--o| CARD : "прикуп"
    GAME ||--|{ GAME_PLAYER : "участники"
    USER ||--o{ GAME_PLAYER : "играет"
    GAME ||--o{ HAND : "руки"
    USER ||--o{ HAND : "держит"
    CARD ||--o{ HAND : "лежит"
    RANK ||--o{ CARD : "ранг"
    SUIT ||--o{ CARD : "масть"
    GAME ||--o{ MOVE : "ходы"
    USER ||--o{ MOVE : "делает"
    MOVE ||--o{ PILE_CARD : "стопка хода"
    GAME ||--o{ PILE_CARD : "стол"
    CARD ||--o{ PILE_CARD : "в стопке"
    GAME ||--o{ DISCARDED_CARD : "бита"
    CARD ||--o{ DISCARDED_CARD : "в бите"
    GAME ||--o{ GAME_EVENT : "события"
    GAME ||--o{ SPECTATOR : "зрители"
    USER ||--o{ SPECTATOR : "наблюдает"
    GAME ||--o{ POLL : "опросы"
    USER ||--o{ POLL : "запускает"
    POLL ||--o{ POLL_VOTE : "голоса"
    USER ||--o{ POLL_VOTE : "голосует"
    USER ||--o{ MESSAGE : "отправляет"
    USER ||--o{ MESSAGE : "получает"
    GAME |o--o{ MESSAGE : "контекст совета"
    GAME ||--o{ RATING_HISTORY : "изменения рейтинга"
    USER ||--o{ RATING_HISTORY : "рейтинг"
    USER ||--o| USER_STATS : "статистика"
```

Основные поля: `users(username, password_hash, rating)`;
`games(status, trump_card_id, current_turn_user_id, claim_rank_id)`;
`game_players(game_id, user_id, position, cards_count, status)`;
`moves(type, claim_rank_id, claim_size, result)`;
`polls(status)`; `poll_votes(poll_id, voter_id, believe)`;
`messages(sender_id, receiver_id, game_id, kind, body, read_at)`;
`rating_history(game_id, user_id, rating_before, rating_after)`.
Полный перечень таблиц и полей — в миграциях `backend/alembic/versions`.

Примечания:

- `games.trump_card_id` и `messages.game_id` nullable; строка `user_stats`
  появляется после первой завершённой партии; закрытое лобби может остаться без
  участников.
- В БД есть ключи, перечисленные в миграциях уникальности и CHECK. Инвариант
  «32 карты, каждая в одном месте» и лимит одного опроса на игрока проверяет
  приложение; при одновременных запросах эти проверки не гарантированы.
