from datetime import UTC, datetime, timedelta
from decimal import Decimal

from trading_strategy.research.domain import ResearchCandle
from trading_strategy.research.indicators import (
    exponential_moving_average,
    true_ranges,
    wilder_average_true_range,
)


def _candle(index: int, high: str, low: str, close: str) -> ResearchCandle:
    return ResearchCandle(
        symbol="BTCUSDT",
        open_time=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=4 * index),
        open=Decimal(close),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("1"),
    )


def test_ema_is_seeded_by_sma_and_uses_exact_decimal_alpha() -> None:
    values = tuple(Decimal(value) for value in (1, 2, 3, 4, 5))

    result = exponential_moving_average(values, 3)

    assert result == (None, None, Decimal("2"), Decimal("3"), Decimal("4"))


def test_wilder_atr_uses_true_range_and_exact_recursive_formula() -> None:
    candles = (
        _candle(0, "10", "8", "9"),
        _candle(1, "12", "9", "11"),
        _candle(2, "13", "10", "12"),
        _candle(3, "14", "12", "13"),
    )

    assert true_ranges(candles) == (
        Decimal("2"),
        Decimal("3"),
        Decimal("3"),
        Decimal("2"),
    )
    assert wilder_average_true_range(candles, 3) == (
        None,
        None,
        Decimal(8) / Decimal(3),
        Decimal("2.444444444444444444444444445"),
    )


def test_indicator_warmup_does_not_invent_values() -> None:
    values = (Decimal("1"), Decimal("2"))
    candles = (_candle(0, "2", "1", "1.5"), _candle(1, "3", "2", "2.5"))

    assert exponential_moving_average(values, 3) == (None, None)
    assert wilder_average_true_range(candles, 3) == (None, None)
