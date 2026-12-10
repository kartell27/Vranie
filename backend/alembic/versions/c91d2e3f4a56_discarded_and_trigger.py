"""discarded cards and hand trigger

Revision ID: c91d2e3f4a56
Revises: a53fae70fc48
Create Date: 2026-12-10 21:20:00

Добавляет таблицу биты и триггер after_hand_change:
после любого изменения руки игрока автоматически скидывает
четвёрки одного достоинства в биту и фиксирует выбывших.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c91d2e3f4a56"
down_revision: Union[str, None] = "a53fae70fc48"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "discarded_cards",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("card_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["card_id"], ["cards.id"]),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("game_id", "card_id"),
    )

    # Правило игры исполняет сама база: любое изменение руки (раздача,
    # отбор карт в стопку, забор стопки) проверяет четвёрки и выбывание.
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

            -- игрок без карт выбывает и выигрывает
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
    op.execute(
        """
        CREATE TRIGGER after_hand_change
        AFTER INSERT OR UPDATE OR DELETE ON hands
        FOR EACH ROW EXECUTE FUNCTION trg_after_hand_change();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS after_hand_change ON hands")
    op.execute("DROP FUNCTION IF EXISTS trg_after_hand_change()")
    op.drop_table("discarded_cards")
