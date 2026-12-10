"""fix premature player out

Revision ID: d4e5f6a7b8c9
Revises: c91d2e3f4a56
Create Date: 2026-12-10 23:20:00

Игрок не выбывает, пока его карты лежат в стопке: проверка нуля карт
учитывает, что карты игрока могут быть на столе (тогда их ещё могут
проверить и вернуть ему).
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c91d2e3f4a56"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION trg_after_hand_change() RETURNS trigger AS $$
        DECLARE
            v_game_id INT := COALESCE(NEW.game_id, OLD.game_id);
            v_user_id INT := COALESCE(NEW.user_id, OLD.user_id);
            v_rank RECORD;
            v_count INT;
        BEGIN
            -- четвёрки одного достоинства уходят в биту
            FOR v_rank IN
                SELECT c.rank_id
                FROM hands h
                JOIN cards c ON c.id = h.card_id
                WHERE h.game_id = v_game_id AND h.user_id = v_user_id
                GROUP BY c.rank_id
                HAVING COUNT(*) = 4
            LOOP
                INSERT INTO discarded_cards (game_id, card_id)
                    SELECT h.game_id, h.card_id
                    FROM hands h
                    JOIN cards c ON c.id = h.card_id
                    WHERE h.game_id = v_game_id
                      AND h.user_id = v_user_id
                      AND c.rank_id = v_rank.rank_id;

                DELETE FROM hands h
                USING cards c
                WHERE c.id = h.card_id
                  AND h.game_id = v_game_id
                  AND h.user_id = v_user_id
                  AND c.rank_id = v_rank.rank_id;

                INSERT INTO game_events (game_id, event_type, payload)
                VALUES (v_game_id, 'four_discarded',
                        jsonb_build_object('user_id', v_user_id,
                                           'rank_id', v_rank.rank_id));
            END LOOP;

            -- актуальный счётчик карт
            SELECT COUNT(*) INTO v_count
            FROM hands
            WHERE game_id = v_game_id AND user_id = v_user_id;

            UPDATE game_players
            SET cards_count = v_count
            WHERE game_id = v_game_id AND user_id = v_user_id;

            -- игрок без карт выбывает, только если его карты не лежат
            -- в стопке на столе: там их ещё могут проверить и вернуть
            IF v_count = 0 AND NOT EXISTS (
                SELECT 1
                FROM pile_cards pc
                JOIN moves m ON m.id = pc.move_id
                WHERE pc.game_id = v_game_id
                  AND m.user_id = v_user_id
                  AND m.type IN ('move', 'continue')
            ) THEN
                UPDATE game_players
                SET status = 'finished'
                WHERE game_id = v_game_id
                  AND user_id = v_user_id
                  AND status = 'playing';

                INSERT INTO game_events (game_id, event_type, payload)
                VALUES (v_game_id, 'player_out',
                        jsonb_build_object('user_id', v_user_id));
            END IF;

            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    # предыдущая версия функции: выбывание без учёта стопки
    op.execute(
        """
        CREATE OR REPLACE FUNCTION trg_after_hand_change() RETURNS trigger AS $$
        DECLARE
            v_game_id INT := COALESCE(NEW.game_id, OLD.game_id);
            v_user_id INT := COALESCE(NEW.user_id, OLD.user_id);
            v_rank RECORD;
            v_count INT;
        BEGIN
            FOR v_rank IN
                SELECT c.rank_id
                FROM hands h
                JOIN cards c ON c.id = h.card_id
                WHERE h.game_id = v_game_id AND h.user_id = v_user_id
                GROUP BY c.rank_id
                HAVING COUNT(*) = 4
            LOOP
                INSERT INTO discarded_cards (game_id, card_id)
                    SELECT h.game_id, h.card_id
                    FROM hands h
                    JOIN cards c ON c.id = h.card_id
                    WHERE h.game_id = v_game_id
                      AND h.user_id = v_user_id
                      AND c.rank_id = v_rank.rank_id;

                DELETE FROM hands h
                USING cards c
                WHERE c.id = h.card_id
                  AND h.game_id = v_game_id
                  AND h.user_id = v_user_id
                  AND c.rank_id = v_rank.rank_id;

                INSERT INTO game_events (game_id, event_type, payload)
                VALUES (v_game_id, 'four_discarded',
                        jsonb_build_object('user_id', v_user_id,
                                           'rank_id', v_rank.rank_id));
            END LOOP;

            SELECT COUNT(*) INTO v_count
            FROM hands
            WHERE game_id = v_game_id AND user_id = v_user_id;

            UPDATE game_players
            SET cards_count = v_count
            WHERE game_id = v_game_id AND user_id = v_user_id;

            IF v_count = 0 THEN
                UPDATE game_players
                SET status = 'finished'
                WHERE game_id = v_game_id
                  AND user_id = v_user_id
                  AND status = 'playing';

                INSERT INTO game_events (game_id, event_type, payload)
                VALUES (v_game_id, 'player_out',
                        jsonb_build_object('user_id', v_user_id));
            END IF;

            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
