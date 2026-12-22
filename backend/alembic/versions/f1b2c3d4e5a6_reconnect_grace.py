"""reconnect grace for disconnected game players

Revision ID: f1b2c3d4e5a6
Revises: e6f7a8b9c0d1
Create Date: 2026-12-22 04:30:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f1b2c3d4e5a6"
down_revision: Union[str, None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "game_players",
        sa.Column("disconnected_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("game_players", "disconnected_at")
