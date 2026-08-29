from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from trading_strategy.research.domain import BarrierOutcome, Direction, ResearchCandle
from trading_strategy.research.study import (
    CandidateEvaluation,
    barrier_outcome,
    calculate_event_metrics,
)

START = datetime(2025, 1, 1, tzinfo=UTC)


def _candle(index: int, high: str, low: str, close: str) -> ResearchCandle:
    return ResearchCandle(
        symbol="BTCUSDT",
        open_time=START + timedelta(hours=4 * index),
        open=Decimal(close),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("1"),
    )


def _candidate(direction: Direction) -> CandidateEvaluation:
    stop = Decimal("90") if direction is Direction.LONG else Decimal("110")
    return CandidateEvaluation(
        symbol="BTCUSDT",
        direction=direction,
        signal_index=0,
        signal_time=START,
        entry=Decimal("100"),
        ema_fast=Decimal("100"),
        ema_slow=Decimal("99"),
        atr=Decimal("5"),
        swing_index=0,
        swing_time=START,
        swing_price=stop,
        stop=stop,
        risk_per_unit=Decimal("10"),
        stop_distance_atr=Decimal("2"),
        overextension_atr=Decimal("0"),
        expected_level=Decimal("130"),
        expected_room_status="LEVEL_AVAILABLE",
        expected_room_r=Decimal("3"),
        risk_usdt=Decimal("25.3125"),
        theoretical_quantity=Decimal("2.53125"),
        theoretical_notional_usdt=Decimal("253.125"),
        reason_codes=(),
    )


@pytest.mark.parametrize(
    ("high", "low", "expected"),
    [
        ("111", "95", BarrierOutcome.TARGET_FIRST),
        ("105", "89", BarrierOutcome.STOP_FIRST),
        ("111", "89", BarrierOutcome.AMBIGUOUS),
        ("105", "95", BarrierOutcome.NEITHER),
    ],
)
def test_barrier_outcomes_do_not_guess_same_candle_path(
    high: str, low: str, expected: BarrierOutcome
) -> None:
    future = (_candle(1, high, low, "100"),)

    assert (
        barrier_outcome(
            future, Direction.LONG, Decimal("100"), Decimal("10"), Decimal("1")
        )
        is expected
    )


def test_event_metrics_long_mfe_mae_barriers_and_horizons() -> None:
    future = (
        _candle(1, "105", "98", "104"),
        _candle(2, "112", "95", "110"),
        _candle(3, "108", "88", "90"),
        _candle(4, "120", "90", "115"),
    )

    metrics = calculate_event_metrics(_candidate(Direction.LONG), future, (1, 3, 4))

    assert metrics.mfe_r == Decimal("2")
    assert metrics.mae_r == Decimal("1.2")
    assert metrics.outcome_1r is BarrierOutcome.TARGET_FIRST
    assert metrics.outcome_2r is BarrierOutcome.STOP_FIRST
    assert metrics.horizon_returns_r == (
        (1, Decimal("0.4")),
        (3, Decimal("-1")),
        (4, Decimal("1.5")),
    )


def test_event_metrics_are_directionally_symmetric_for_short() -> None:
    long_future = (
        _candle(1, "105", "98", "104"),
        _candle(2, "112", "95", "110"),
        _candle(3, "108", "88", "90"),
        _candle(4, "120", "90", "115"),
    )
    short_future = tuple(
        ResearchCandle(
            symbol=candle.symbol,
            open_time=candle.open_time,
            open=Decimal("200") - candle.open,
            high=Decimal("200") - candle.low,
            low=Decimal("200") - candle.high,
            close=Decimal("200") - candle.close,
            volume=candle.volume,
        )
        for candle in long_future
    )

    long_metrics = calculate_event_metrics(
        _candidate(Direction.LONG), long_future, (1, 3, 4)
    )
    short_metrics = calculate_event_metrics(
        _candidate(Direction.SHORT), short_future, (1, 3, 4)
    )

    assert short_metrics == long_metrics


def test_excursions_are_clamped_to_nonnegative_values() -> None:
    favorable_only = (_candle(1, "120", "101", "110"),)

    metrics = calculate_event_metrics(
        _candidate(Direction.LONG), favorable_only, (1,)
    )

    assert metrics.mfe_r == Decimal("2")
    assert metrics.mae_r == Decimal("0")
