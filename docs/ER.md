# ER-диаграмма модели предметной области

Сущности и связи системы «Враньё». Нотация «воронья лапка»: `||` значит ровно один,
`o{` значит ноль или много, `|{` значит один или много, `o|` значит ноль или один.
Диаграмма написана на Mermaid, GitHub сам превращает её в картинку.

```mermaid
erDiagram
    USER ||--o{ REFRESH_TOKEN : "сессии входа"
    USER ||--o{ LOBBY : "владеет"
    LOBBY ||--|{ LOBBY_PLAYER : "собирает"
    USER ||--o{ LOBBY_PLAYER : "вступает в"
    LOBBY ||--o{ CHAT_MESSAGE : "содержит"
    USER ||--o{ CHAT_MESSAGE : "пишет"
    LOBBY ||--o| GAME : "порождает"
    GAME }|--|| CARD : "прикуп"
    GAME ||--|{ GAME_PLAYER : "состав партии"
    USER ||--o{ GAME_PLAYER : "играет"
    GAME ||--o{ HAND : "раздаёт"
    USER ||--o{ HAND : "держит"
    CARD ||--o{ HAND : "раздаётся"
    RANK ||--o{ CARD : "достоинство"
    SUIT ||--o{ CARD : "масть"
    GAME ||--o{ MOVE : "состоит из ходов"
    USER ||--o{ MOVE : "делает"
    MOVE ||--o{ PILE_CARD : "кладёт в стопку"
    GAME ||--o{ PILE_CARD : "на столе"
    CARD ||--o{ PILE_CARD : "в стопке"
    GAME ||--o{ DISCARDED_CARD : "бита"
    CARD ||--o{ DISCARDED_CARD : "в бите"
    GAME ||--o{ GAME_EVENT : "журналирует"
    GAME ||--o{ SPECTATOR : "смотрят"
    USER ||--o{ SPECTATOR : "наблюдает"
    GAME ||--o{ POLL : "опросы"
    USER ||--o{ POLL : "запускает"
    POLL ||--o{ POLL_VOTE : "собирает"
    USER ||--o{ POLL_VOTE : "голосует"
    USER ||--o{ MESSAGE : "отправляет"
    USER ||--o{ MESSAGE : "получает"
    GAME ||--o{ MESSAGE : "контекст совета"
    GAME ||--o{ RATING_HISTORY : "меняет рейтинг"
    USER ||--o{ RATING_HISTORY : "рейтинг после партии"
    USER ||--|| USER_STATS : "статистика"

    USER {
        int id PK
        string username "уникален"
        string password_hash
        int rating "не меньше нуля"
    }
    LOBBY {
        int id PK
        string status "open, in_game или closed"
        int max_players "не меньше двух"
    }
    GAME {
        int id PK
        string status "active или finished"
        int trump_card_id FK "одна карта в прикупе"
        int current_turn_user_id FK "чей ход"
        int claim_rank_id FK "текущая заявка"
    }
    GAME_PLAYER {
        int game_id PK, FK
        int user_id PK, FK
        int position "порядок хода"
        int cards_count "не меньше нуля"
        string status "playing, finished или left"
    }
    MOVE {
        int id PK
        int game_id FK
        int user_id FK
        string type "move, continue или check"
        int claim_rank_id "заявленное достоинство"
        int claim_size "1–3 карты"
        string result "truth или lie, только у проверки"
    }
    POLL {
        int id PK
        int game_id FK
        int asker_id FK
        string status "open или closed"
    }
    MESSAGE {
        int id PK
        int sender_id FK
        int receiver_id FK "отправитель не получатель"
        int game_id FK "партия, про которую совет"
        string kind "hint_request, hint_reply или plain"
    }
```

## Пояснения к связям

- Колода (`suits`, `ranks`, `cards`) это неизменный справочник: 4 масти, 8 рангов, 32 карты. Заполнен миграцией, остальные сущности ссылаются на него.
- Карта в игре лежит ровно в одном месте: на руке (`hands`), в стопке (`pile_cards`), в прикупе (`games.trump_card_id`) или в бите (`discarded_cards`). В сумме всегда 32.
- Лобби порождает одну партию (`||--o|`): после старта комната переходит в `in_game`, повторный старт из того же лобби не предусмотрен.
- У игрока за партию не больше одного опроса, это проверяется при создании. Зритель голосует в опросе один раз, за это отвечает парный ключ `(poll_id, voter_id)`.
- Сообщения двусторонние по одной сущности: `sender_id` и `receiver_id` оба ссылаются на `users`.
