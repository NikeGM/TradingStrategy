"""Initial market-data schema."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from trading_strategy.db.base import Base

MARKET_VALUE_PRECISION = 38
MARKET_VALUE_SCALE = 18


class Instrument(Base):
    """An exchange instrument for which market data can be stored."""

    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "category",
            "symbol",
            name="uq_instruments_exchange_category_symbol",
        ),
        CheckConstraint("char_length(btrim(exchange)) > 0", name="exchange_not_empty"),
        CheckConstraint("char_length(btrim(category)) > 0", name="category_not_empty"),
        CheckConstraint("char_length(btrim(symbol)) > 0", name="symbol_not_empty"),
        CheckConstraint("char_length(btrim(base_asset)) > 0", name="base_asset_not_empty"),
        CheckConstraint("char_length(btrim(quote_asset)) > 0", name="quote_asset_not_empty"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    base_asset: Mapped[str] = mapped_column(String(32), nullable=False)
    quote_asset: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Candle(Base):
    """A single OHLCV candle uniquely identified by instrument, timeframe, and time."""

    __tablename__ = "candles"
    __table_args__ = (
        PrimaryKeyConstraint(
            "instrument_id", "timeframe", "open_time", name="pk_candles"
        ),
        CheckConstraint("char_length(btrim(timeframe)) > 0", name="timeframe_not_empty"),
        CheckConstraint(
            '"open" > 0 AND high > 0 AND low > 0 AND close > 0',
            name="prices_positive",
        ),
        CheckConstraint("volume >= 0", name="volume_nonnegative"),
        CheckConstraint(
            "turnover IS NULL OR turnover >= 0", name="turnover_nonnegative"
        ),
        CheckConstraint("high >= low", name="high_not_below_low"),
        CheckConstraint('high >= "open"', name="high_not_below_open"),
        CheckConstraint("high >= close", name="high_not_below_close"),
        CheckConstraint('low <= "open"', name="low_not_above_open"),
        CheckConstraint("low <= close", name="low_not_above_close"),
    )

    instrument_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "instruments.id",
            name="fk_candles_instrument_id_instruments",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[Decimal] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=False
    )
    high: Mapped[Decimal] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=False
    )
    low: Mapped[Decimal] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=False
    )
    close: Mapped[Decimal] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=False
    )
    volume: Mapped[Decimal] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=False
    )
    turnover: Mapped[Decimal | None] = mapped_column(
        Numeric(MARKET_VALUE_PRECISION, MARKET_VALUE_SCALE), nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
