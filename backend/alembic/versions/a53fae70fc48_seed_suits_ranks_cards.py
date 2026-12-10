"""seed suits ranks cards

Revision ID: a53fae70fc48
Revises: 281f05a37855
Create Date: 2026-11-26 18:10:00

Заполняет справочники: 4 масти, 8 рангов и все 32 карты колоды.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "a53fae70fc48"
down_revision: Union[str, None] = "281f05a37855"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SUITS = ["spades", "hearts", "diamonds", "clubs"]
RANKS = ["7", "8", "9", "10", "J", "Q", "K", "A"]


def upgrade() -> None:
    suits_table = sa.table("suits", sa.column("id", sa.Integer), sa.column("name", sa.String))
    ranks_table = sa.table("ranks", sa.column("id", sa.Integer), sa.column("name", sa.String))
    cards_table = sa.table(
        "cards",
        sa.column("id", sa.Integer),
        sa.column("rank_id", sa.Integer),
        sa.column("suit_id", sa.Integer),
    )

    op.bulk_insert(suits_table, [{"id": i + 1, "name": name} for i, name in enumerate(SUITS)])
    op.bulk_insert(ranks_table, [{"id": i + 1, "name": name} for i, name in enumerate(RANKS)])

    card_id = 1
    cards = []
    for rank_id in range(1, len(RANKS) + 1):
        for suit_id in range(1, len(SUITS) + 1):
            cards.append({"id": card_id, "rank_id": rank_id, "suit_id": suit_id})
            card_id += 1
    op.bulk_insert(cards_table, cards)


def downgrade() -> None:
    op.execute("TRUNCATE cards, ranks, suits RESTART IDENTITY CASCADE")
