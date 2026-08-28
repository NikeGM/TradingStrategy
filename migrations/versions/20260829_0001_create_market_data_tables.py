"""Create instruments and candles tables.

Revision ID: 20260829_0001
Revises:
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("base_asset", sa.String(length=32), nullable=False),
        sa.Column("quote_asset", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(btrim(exchange)) > 0",
            name=op.f("ck_instruments_exchange_not_empty"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(category)) > 0",
            name=op.f("ck_instruments_category_not_empty"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(symbol)) > 0",
            name=op.f("ck_instruments_symbol_not_empty"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(base_asset)) > 0",
            name=op.f("ck_instruments_base_asset_not_empty"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(quote_asset)) > 0",
            name=op.f("ck_instruments_quote_asset_not_empty"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_instruments"),
        sa.UniqueConstraint(
            "exchange",
            "category",
            "symbol",
            name="uq_instruments_exchange_category_symbol",
        ),
    )

    op.create_table(
        "candles",
        sa.Column("instrument_id", sa.BigInteger(), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("high", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("low", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("close", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("volume", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("turnover", sa.Numeric(precision=38, scale=18), nullable=True),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(btrim(timeframe)) > 0",
            name=op.f("ck_candles_timeframe_not_empty"),
        ),
        sa.CheckConstraint(
            '"open" > 0 AND high > 0 AND low > 0 AND close > 0',
            name=op.f("ck_candles_prices_positive"),
        ),
        sa.CheckConstraint(
            "volume >= 0", name=op.f("ck_candles_volume_nonnegative")
        ),
        sa.CheckConstraint(
            "turnover IS NULL OR turnover >= 0",
            name=op.f("ck_candles_turnover_nonnegative"),
        ),
        sa.CheckConstraint(
            "high >= low", name=op.f("ck_candles_high_not_below_low")
        ),
        sa.CheckConstraint(
            'high >= "open"', name=op.f("ck_candles_high_not_below_open")
        ),
        sa.CheckConstraint(
            "high >= close", name=op.f("ck_candles_high_not_below_close")
        ),
        sa.CheckConstraint(
            'low <= "open"', name=op.f("ck_candles_low_not_above_open")
        ),
        sa.CheckConstraint(
            "low <= close", name=op.f("ck_candles_low_not_above_close")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name="fk_candles_instrument_id_instruments",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id", "timeframe", "open_time", name="pk_candles"
        ),
    )


def downgrade() -> None:
    op.drop_table("candles")
    op.drop_table("instruments")
