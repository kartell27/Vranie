"""rating procedure and views

Revision ID: e6f7a8b9c0d1
Revises: d4e5f6a7b8c9
Create Date: 2026-12-11 02:05:00

Этап 7. Хранимая процедура recalc_ratings пересчитывает рейтинг ELO
после завершения партии, пишет историю и обновляет статистику
(партии/победы/блефы). Представления leaderboard и bluff_stats_view
для выдачи в API.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Процедура срабатывает ровно один раз на партию: повторный вызов
    # ничего не делает, если история рейтинга уже записана.
    op.execute(
        """
        CREATE OR REPLACE PROCEDURE recalc_ratings(p_game_id INT)
        LANGUAGE plpgsql AS $$
        DECLARE
            v_loser_id INT;
            v_k INT := 32;  -- классическая шахматная константа ELO
            v_ids INT[];
            v_befores INT[];
            v_statuses TEXT[];
            v_total INT;
            i INT;
            j INT;
            v_delta NUMERIC;
            v_expected NUMERIC;
            v_score NUMERIC;
        BEGIN
            -- только завершённую партию и только один раз
            IF NOT EXISTS (SELECT 1 FROM games WHERE id = p_game_id AND status = 'finished') THEN
                RETURN;
            END IF;
            IF EXISTS (SELECT 1 FROM rating_history WHERE game_id = p_game_id) THEN
                RETURN;
            END IF;

            SELECT (payload->>'loser_id')::INT INTO v_loser_id
            FROM game_events
            WHERE game_id = p_game_id AND event_type = 'game_finished'
            ORDER BY id DESC LIMIT 1;

            -- снимок рейтингов до любых изменений: дельты считаем
            -- все сразу, иначе поздние игроки увидят уже обновлённые рейтинги
            SELECT array_agg(user_id ORDER BY position),
                   array_agg(rating ORDER BY position),
                   array_agg(status ORDER BY position)
            INTO v_ids, v_befores, v_statuses
            FROM game_players gp
            JOIN users u ON u.id = gp.user_id
            WHERE gp.game_id = p_game_id;
            v_total := array_length(v_ids, 1);

            -- рейтинг: каждый игрок сравнивается с каждым.
            -- победитель получает 1, двое невыбывших друг против друга 0.5,
            -- проигравший (включая досрочно вышедшего) 0.
            FOR i IN 1..v_total LOOP
                v_delta := 0;
                FOR j IN 1..v_total LOOP
                    CONTINUE WHEN i = j;
                    v_expected := 1.0 / (1.0 + power(10.0, (v_befores[j] - v_befores[i])::NUMERIC / 400.0));
                    v_score := CASE
                        WHEN v_ids[i] = v_loser_id OR v_statuses[i] = 'left' THEN 0.0
                        WHEN v_ids[j] = v_loser_id OR v_statuses[j] = 'left' THEN 1.0
                        ELSE 0.5
                    END;
                    v_delta := v_delta + v_k * (v_score - v_expected);
                END LOOP;

                UPDATE users SET rating = rating + round(v_delta)
                WHERE id = v_ids[i];

                INSERT INTO rating_history (game_id, user_id, rating_before, rating_after)
                VALUES (p_game_id, v_ids[i], v_befores[i], v_befores[i] + round(v_delta));
            END LOOP;

            -- партии/победы/поражения: выбывшие выиграли, оставшийся с картами
            -- или досрочно вышедший проиграл
            INSERT INTO user_stats (user_id, games_played, wins, losses, bluffs_success, bluffs_caught)
                SELECT gp.user_id, 1,
                       CASE WHEN gp.user_id != v_loser_id AND gp.status != 'left' THEN 1 ELSE 0 END,
                       CASE WHEN gp.user_id = v_loser_id OR gp.status = 'left' THEN 1 ELSE 0 END,
                       0, 0
                FROM game_players gp
                WHERE gp.game_id = p_game_id
            ON CONFLICT (user_id) DO UPDATE SET
                games_played = user_stats.games_played + 1,
                wins = user_stats.wins + EXCLUDED.wins,
                losses = user_stats.losses + EXCLUDED.losses;

            -- блефы считаем по журналу событий: живая стопка (pile_cards)
            -- к концу партии разобрана, а события ходов хранят card_ids.
            --
            -- пойманные: ход, предшествующий проверке с результатом lie
            UPDATE user_stats us
            SET bluffs_caught = us.bluffs_caught + t.cnt
            FROM (
                SELECT ev.payload->>'author_id' AS user_id, COUNT(*) AS cnt
                FROM game_events ev
                WHERE ev.game_id = p_game_id
                  AND ev.event_type = 'bluff_checked'
                  AND ev.payload->>'result' = 'lie'
                GROUP BY ev.payload->>'author_id'
            ) t
            WHERE us.user_id = t.user_id::INT;

            -- успешные: ходы с несовпавшей заявкой, не ставшие целью lie-проверки
            UPDATE user_stats us
            SET bluffs_success = us.bluffs_success + t.cnt
            FROM (
                SELECT ev.payload->>'user_id' AS user_id, COUNT(*) AS cnt
                FROM game_events ev
                WHERE ev.game_id = p_game_id
                  AND ev.event_type IN ('move_made', 'move_continued')
                  AND EXISTS (
                      SELECT 1
                      FROM jsonb_array_elements(ev.payload->'card_ids') AS cid
                      JOIN cards c ON c.id = cid::TEXT::INT
                      WHERE c.rank_id != (ev.payload->>'claim_rank_id')::INT
                  )
                  AND NOT EXISTS (
                      -- этот же ход является последним перед lie-проверкой
                      SELECT 1 FROM game_events chk
                      WHERE chk.game_id = p_game_id
                        AND chk.event_type = 'bluff_checked'
                        AND chk.payload->>'result' = 'lie'
                        AND chk.payload->>'author_id' = ev.payload->>'user_id'
                        AND NOT EXISTS (
                            SELECT 1 FROM game_events between_ev
                            WHERE between_ev.game_id = p_game_id
                              AND between_ev.event_type IN ('move_made', 'move_continued')
                              AND between_ev.id > ev.id AND between_ev.id < chk.id
                        )
                  )
                GROUP BY ev.payload->>'user_id'
            ) t
            WHERE us.user_id = t.user_id::INT;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE VIEW leaderboard AS
        SELECT u.id AS user_id, u.username, u.rating,
               COALESCE(s.games_played, 0) AS games_played,
               COALESCE(s.wins, 0) AS wins,
               COALESCE(s.losses, 0) AS losses
        FROM users u
        LEFT JOIN user_stats s ON s.user_id = u.id
        ORDER BY u.rating DESC;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE VIEW bluff_stats_view AS
        SELECT u.id AS user_id, u.username,
               COALESCE(s.bluffs_success, 0) AS bluffs_success,
               COALESCE(s.bluffs_caught, 0) AS bluffs_caught,
               COALESCE(s.bluffs_success, 0) + COALESCE(s.bluffs_caught, 0) AS total_bluffs,
               CASE WHEN COALESCE(s.bluffs_success, 0) + COALESCE(s.bluffs_caught, 0) > 0
                    THEN round(100.0 * s.bluffs_caught
                               / (s.bluffs_success + s.bluffs_caught))
                    ELSE 0
               END AS caught_percent
        FROM users u
        LEFT JOIN user_stats s ON s.user_id = u.id;
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS bluff_stats_view")
    op.execute("DROP VIEW IF EXISTS leaderboard")
    op.execute("DROP PROCEDURE IF EXISTS recalc_ratings(INT)")
