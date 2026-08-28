"""Immutable market-data values independent of transport and persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal


class DomainValidationError(ValueError):
    """Raised when normalized market data violates domain invariants."""


def _require_non_empty(value: str, field: str) -> None:
    if not isinstance(value, str) or not value:
        raise DomainValidationError(f"{field} must be a non-empty string")


def _require_utc(value: datetime, field: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise DomainValidationError(f"{field} must be a timezone-aware UTC datetime")
    if value.utcoffset() != timedelta(0):
        raise DomainValidationError(f"{field} must be a timezone-aware UTC datetime")


def _require_decimal(value: Decimal, field: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise DomainValidationError(f"{field} must be a finite Decimal")


@dataclass(frozen=True, slots=True)
class InstrumentInfo:
    """Normalized public metadata for one exchange instrument."""

    symbol: str
    category: str
    contract_type: str
    status: str
    base_asset: str
    quote_asset: str
    launch_time: datetime

    def __post_init__(self) -> None:
        for field in (
            "symbol",
            "category",
            "contract_type",
            "status",
            "base_asset",
            "quote_asset",
        ):
            _require_non_empty(getattr(self, field), field)
        _require_utc(self.launch_time, "launch_time")


@dataclass(frozen=True, slots=True)
class MarketCandle:
    """A validated, closed-candle candidate normalized from exchange data."""

    symbol: str
    timeframe: str
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal

    def __post_init__(self) -> None:
        _require_non_empty(self.symbol, "symbol")
        if self.timeframe != "4H":
            raise DomainValidationError("timeframe must equal '4H'")
        _require_utc(self.open_time, "open_time")

        for field in ("open", "high", "low", "close", "volume", "turnover"):
            _require_decimal(getattr(self, field), field)
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise DomainValidationError("OHLC values must be positive")
        if self.volume < 0:
            raise DomainValidationError("volume must be nonnegative")
        if self.turnover < 0:
            raise DomainValidationError("turnover must be nonnegative")
        if self.high < max(self.open, self.low, self.close):
            raise DomainValidationError("high must not be below open, low, or close")
        if self.low > min(self.open, self.high, self.close):
            raise DomainValidationError("low must not be above open, high, or close")
