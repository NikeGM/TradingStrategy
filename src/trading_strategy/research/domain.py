"""Immutable values shared by the read-only research pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum


class ResearchError(RuntimeError):
    """A safe expected research failure."""


class ResearchDataError(ResearchError):
    """Persisted data cannot support the configured research."""


class ResearchCalculationError(ResearchError):
    """A deterministic calculation invariant was violated."""


class Direction(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"

    @property
    def multiplier(self) -> Decimal:
        return Decimal(1) if self is Direction.LONG else Decimal(-1)


class BarrierOutcome(StrEnum):
    TARGET_FIRST = "TARGET_FIRST"
    STOP_FIRST = "STOP_FIRST"
    AMBIGUOUS = "AMBIGUOUS"
    NEITHER = "NEITHER"


@dataclass(frozen=True, slots=True)
class ResearchCandle:
    """A persisted closed candle detached from SQLAlchemy state."""

    symbol: str
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ResearchDataError("research candle symbol must not be empty")
        if self.open_time.tzinfo is None or self.open_time.utcoffset() != timedelta(0):
            raise ResearchDataError("research candle open_time must be timezone-aware UTC")
        object.__setattr__(self, "open_time", self.open_time.astimezone(UTC))
        values = (self.open, self.high, self.low, self.close, self.volume)
        if any(not isinstance(value, Decimal) or not value.is_finite() for value in values):
            raise ResearchDataError("research candle values must be finite Decimal values")


@dataclass(frozen=True, slots=True)
class SymbolResearchData:
    symbol: str
    candles: tuple[ResearchCandle, ...]
    in_sample_count: int

    @property
    def in_sample(self) -> tuple[ResearchCandle, ...]:
        return self.candles[: self.in_sample_count]

    @property
    def out_of_sample(self) -> tuple[ResearchCandle, ...]:
        return self.candles[self.in_sample_count :]


@dataclass(frozen=True, slots=True)
class DataPartition:
    symbol: str
    in_sample_count: int
    in_sample_start: datetime
    in_sample_end: datetime
    out_of_sample_count: int
    out_of_sample_start: datetime
    out_of_sample_end: datetime
    warmup_rows: int
    horizon_excluded_rows: int
    eligible_signal_rows: int
