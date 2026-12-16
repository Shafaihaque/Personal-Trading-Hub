"""baseline schema

Replaces the earlier migration chain, which could not run on an empty
database (it dropped tables that never existed) and had no migrations for
candles_1h, candles_1d or paper_trades. The live database was built by
Base.metadata.create_all(), so every step here checks whether the table
already exists. That makes it safe to run against both an empty database
and the existing create_all-built one.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _create_candle_table(name: str, short: str) -> None:
    if _has_table(name):
        return
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("bucket_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(18, 6), nullable=False),
        sa.Column("high", sa.Numeric(18, 6), nullable=False),
        sa.Column("low", sa.Numeric(18, 6), nullable=False),
        sa.Column("close", sa.Numeric(18, 6), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("symbol", "bucket_start", name=f"uq_{short}_symbol_bucket"),
    )
    op.create_index(f"ix_{name}_id", name, ["id"])
    op.create_index(f"ix_{name}_symbol", name, ["symbol"])
    op.create_index(f"ix_{name}_bucket_start", name, ["bucket_start"])
    op.create_index(f"ix_{short}_bucket_start", name, ["bucket_start"])


def upgrade() -> None:
    if not _has_table("users"):
        op.create_table(
            "users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("email", sa.String(), nullable=False),
            sa.Column("hashed_password", sa.String(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
        )
        op.create_index("ix_users_email", "users", ["email"], unique=True)
        op.create_index("ix_users_id", "users", ["id"])

    _create_candle_table("candles_1m", "c1m")
    _create_candle_table("candles_5m", "c5m")
    _create_candle_table("candles_1h", "c1h")
    _create_candle_table("candles_1d", "c1d")

    if not _has_table("paper_trades"):
        op.create_table(
            "paper_trades",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("symbol", sa.String(16), nullable=False),
            sa.Column("side", sa.String(4), nullable=False),
            sa.Column("qty", sa.Numeric(18, 6), nullable=False),
            sa.Column("price", sa.Numeric(18, 6), nullable=False),
            sa.Column("executed_at", sa.TIMESTAMP(timezone=True), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
        )
        op.create_index("ix_paper_trades_id", "paper_trades", ["id"])
        op.create_index("ix_paper_trades_symbol", "paper_trades", ["symbol"])
        op.create_index("ix_paper_trades_executed_at", "paper_trades", ["executed_at"])


def downgrade() -> None:
    for name in ("paper_trades", "candles_1d", "candles_1h", "candles_5m", "candles_1m", "users"):
        op.drop_table(name)
