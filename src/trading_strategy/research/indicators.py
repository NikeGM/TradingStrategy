"""Pure exact indicators used by the fixed breakout baseline."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from trading_strategy.research.domain import ResearchCandle


def exponential_moving_average(
    values: Sequence[Decimal], period: int
) -> tuple[Decimal | None, ...]:
    """Return an EMA seeded by the SMA of the first ``period`` values."""

    if period <= 0:
        raise ValueError("EMA period must be positive")
    if any(not isinstance(value, Decimal) or not value.is_finite() for value in values):
        raise ValueError("EMA values must be finite Decimal values")

    result: list[Decimal | None] = [None] * len(values)
    if len(values) < period:
        return tuple(result)

    seed = sum(values[:period], start=Decimal(0)) / Decimal(period)
    result[period - 1] = seed
    alpha = Decimal(2) / Decimal(period + 1)
    previous = seed
    for index in range(period, len(values)):
        previous = (values[index] - previous) * alpha + previous
        result[index] = previous
    return tuple(result)


def true_ranges(candles: Sequence[ResearchCandle]) -> tuple[Decimal, ...]:
    """Return true range, using high-low for the first candle."""

    if not candles:
        return ()
    ranges = [candles[0].high - candles[0].low]
    for previous, current in zip(candles, candles[1:], strict=False):
        ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    return tuple(ranges)


def wilder_average_true_range(
    candles: Sequence[ResearchCandle], period: int
) -> tuple[Decimal | None, ...]:
    """Return Wilder ATR seeded by the mean of the first ``period`` TR values."""

    if period <= 0:
        raise ValueError("ATR period must be positive")
    ranges = true_ranges(candles)
    result: list[Decimal | None] = [None] * len(candles)
    if len(ranges) < period:
        return tuple(result)

    previous = sum(ranges[:period], start=Decimal(0)) / Decimal(period)
    result[period - 1] = previous
    period_decimal = Decimal(period)
    for index in range(period, len(ranges)):
        previous = (previous * Decimal(period - 1) + ranges[index]) / period_decimal
        result[index] = previous
    return tuple(result)
