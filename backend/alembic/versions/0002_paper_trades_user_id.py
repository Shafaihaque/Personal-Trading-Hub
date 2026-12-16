"""add paper_trades.user_id

Paper trades become per-user. Rows created before this migration belong to
the old shared demo portfolio; they keep user_id NULL and are no longer
returned by any endpoint.

Revision ID: 0002_paper_trades_user_id
Revises: 0001_baseline
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_paper_trades_user_id"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("paper_trades")}
    if "user_id" in cols:
        return
    with op.batch_alter_table("paper_trades") as batch:
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_paper_trades_user_id", "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_paper_trades_user_id", ["user_id"])


def downgrade() -> None:
    with op.batch_alter_table("paper_trades") as batch:
        batch.drop_index("ix_paper_trades_user_id")
        batch.drop_constraint("fk_paper_trades_user_id", type_="foreignkey")
        batch.drop_column("user_id")
