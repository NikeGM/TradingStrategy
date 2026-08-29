from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from trading_strategy.research.domain import Direction, ResearchCandle, SymbolResearchData
from trading_strategy.research.study import (
    INSUFFICIENT_EXPECTED_ROOM,
    OVEREXTENDED,
    STOP_TOO_CLOSE,
    STOP_TOO_FAR,
    TREND_FILTER,
    BreakoutStudy,
    find_latest_confirmed_swing,
    is_breakout,
)
from trading_strategy.strategy_config import load_strategy_config

START = datetime(2025, 1, 1, tzinfo=UTC)


def _candle(
    index: int,
    *,
    close: str,
    high: str,
    low: str,
    symbol: str = "BTCUSDT",
) -> ResearchCandle:
    return ResearchCandle(
        symbol=symbol,
        open_time=START + timedelta(hours=4 * index),
        open=Decimal(close),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("1"),
    )


def _long_sequence() -> tuple[ResearchCandle, ...]:
    values = (
        ("10", "11", "9"),
        ("16", "18", "15"),
        ("11", "12", "10"),
        ("12", "13", "11"),
        ("10", "11", "9"),
        ("12", "13", "11"),
        ("15", "16", "12"),
        ("15", "16", "14"),
        ("14", "15", "13"),
        ("16", "17", "14"),
        ("16", "17", "15"),
        ("15", "16", "14"),
        ("17", "18", "15"),
    )
    return tuple(
        _candle(index, close=close, high=high, low=low)
        for index, (close, high, low) in enumerate(values)
    )


def _mirror(
    candles: tuple[ResearchCandle, ...], constant: Decimal = Decimal("30")
) -> tuple[ResearchCandle, ...]:
    return tuple(
        ResearchCandle(
            symbol="MIRRORUSDT",
            open_time=candle.open_time,
            open=constant - candle.open,
            high=constant - candle.low,
            low=constant - candle.high,
            close=constant - candle.close,
            volume=candle.volume,
        )
        for candle in candles
    )


def _small_study() -> BreakoutStudy:
    loaded = load_strategy_config()
    config = replace(
        loaded.research.breakout,
        breakout_lookback_bars=3,
        ema_fast_period=2,
        ema_slow_period=3,
        atr_period=2,
        swing_left_bars=1,
        swing_right_bars=1,
        swing_search_bars=5,
        min_stop_atr=Decimal("0.5"),
        max_stop_atr=Decimal("5"),
        max_overextension_atr=Decimal("10"),
        expected_reward_lookback_bars=5,
        min_expected_reward_r=Decimal("0.1"),
        event_horizon_bars=3,
        horizon_bars=(1, 2, 3),
        oos_start_utc=START + timedelta(hours=40),
    )
    return BreakoutStudy(config, loaded.portfolio)


def _boundary_candles(
    swing_low: Decimal, expected_high: Decimal = Decimal("110")
) -> tuple[ResearchCandle, ...]:
    neighbor_low = swing_low + Decimal(1)
    return (
        _candle(0, close="99", high="101", low="98"),
        _candle(1, close="100", high=str(expected_high), low="99"),
        _candle(2, close="99", high="101", low="98"),
        _candle(3, close="100", high="101", low=str(neighbor_low)),
        _candle(4, close=str(swing_low), high="99", low=str(swing_low)),
        _candle(5, close="99", high="101", low=str(neighbor_low)),
        _candle(6, close="100", high="101", low="99"),
    )


def test_breakout_uses_only_previous_bars_and_strict_close_comparison() -> None:
    candles = _long_sequence()

    assert is_breakout(candles, 6, Direction.LONG, 3)
    assert not is_breakout(candles, 6, Direction.SHORT, 3)
    equal_to_prior_high = list(candles)
    equal_to_prior_high[6] = _candle(6, close="13", high="16", low="12")
    assert not is_breakout(equal_to_prior_high, 6, Direction.LONG, 3)


def test_future_changes_do_not_change_signal_filters_stop_or_sizing_at_t() -> None:
    study = _small_study()
    original = _long_sequence()
    changed_future = list(original)
    for index in range(7, len(changed_future)):
        changed_future[index] = _candle(
            index,
            close=str(100 + index),
            high=str(101 + index),
            low=str(99 + index),
        )

    before = study.evaluate_candidate_at(original, 6, Direction.LONG)
    after = study.evaluate_candidate_at(changed_future, 6, Direction.LONG)

    assert before is not None and before.accepted
    assert after == before


def test_long_short_mirror_has_symmetric_acceptance_risk_and_sizing() -> None:
    study = _small_study()
    long_candidate = study.evaluate_candidate_at(
        _long_sequence(), 6, Direction.LONG
    )
    short_candidate = study.evaluate_candidate_at(
        _mirror(_long_sequence()), 6, Direction.SHORT
    )

    assert long_candidate is not None and long_candidate.accepted
    assert short_candidate is not None and short_candidate.accepted
    assert short_candidate.reason_codes == long_candidate.reason_codes
    assert short_candidate.risk_per_unit == long_candidate.risk_per_unit
    assert short_candidate.stop_distance_atr == long_candidate.stop_distance_atr
    assert short_candidate.theoretical_quantity == long_candidate.theoretical_quantity
    assert (
        short_candidate.theoretical_notional_usdt
        == long_candidate.theoretical_notional_usdt
    )


def test_swing_is_not_available_until_right_bar_confirmation() -> None:
    candles = (
        _candle(0, close="10", high="11", low="9"),
        _candle(1, close="9", high="10", low="8"),
        _candle(2, close="8", high="9", low="7"),
        _candle(3, close="9", high="10", low="8"),
    )

    assert (
        find_latest_confirmed_swing(
            candles,
            2,
            Direction.LONG,
            left_bars=1,
            right_bars=1,
            search_bars=4,
        )
        is None
    )
    assert (
        find_latest_confirmed_swing(
            candles,
            3,
            Direction.LONG,
            left_bars=1,
            right_bars=1,
            search_bars=4,
        )
        == 2
    )


def test_stop_boundaries_overextension_boundary_and_exact_decimal_sizing() -> None:
    loaded = load_strategy_config()
    config = replace(loaded.research.breakout, expected_reward_lookback_bars=5)
    study = BreakoutStudy(config, loaded.portfolio)

    minimum = study._evaluate_candidate(  # noqa: SLF001 - exact rule boundary
        _boundary_candles(Decimal("97.5")),
        6,
        Direction.LONG,
        Decimal("95"),
        Decimal("94"),
        Decimal("2"),
    )
    maximum = study._evaluate_candidate(  # noqa: SLF001 - exact rule boundary
        _boundary_candles(Decimal("94.5")),
        6,
        Direction.LONG,
        Decimal("99"),
        Decimal("98"),
        Decimal("2"),
    )

    assert minimum.accepted
    assert minimum.stop_distance_atr == Decimal("1.5")
    assert minimum.overextension_atr == Decimal("2.5")
    assert maximum.accepted
    assert maximum.stop_distance_atr == Decimal("3")
    assert maximum.risk_per_unit == Decimal("6")

    sized = study._evaluate_candidate(  # noqa: SLF001 - exact sizing assertion
        _boundary_candles(Decimal("96")),
        6,
        Direction.LONG,
        Decimal("99"),
        Decimal("98"),
        Decimal("2"),
    )
    assert sized.accepted
    assert sized.risk_usdt == Decimal("25.3125")
    assert sized.risk_per_unit == Decimal("4.5")
    assert sized.theoretical_quantity == Decimal("5.625")
    assert sized.theoretical_notional_usdt == Decimal("562.500")

    too_close = study._evaluate_candidate(  # noqa: SLF001 - just outside boundary
        _boundary_candles(Decimal("97.52")),
        6,
        Direction.LONG,
        Decimal("99"),
        Decimal("98"),
        Decimal("2"),
    )
    too_far = study._evaluate_candidate(  # noqa: SLF001 - just outside boundary
        _boundary_candles(Decimal("94.48")),
        6,
        Direction.LONG,
        Decimal("99"),
        Decimal("98"),
        Decimal("2"),
    )
    overextended = study._evaluate_candidate(  # noqa: SLF001 - just outside boundary
        _boundary_candles(Decimal("97.5")),
        6,
        Direction.LONG,
        Decimal("94.99"),
        Decimal("94"),
        Decimal("2"),
    )
    assert too_close.reason_codes == (STOP_TOO_CLOSE,)
    assert too_far.reason_codes == (STOP_TOO_FAR,)
    assert overextended.reason_codes == (OVEREXTENDED,)


def test_expected_room_must_be_strictly_greater_than_one_r() -> None:
    loaded = load_strategy_config()
    config = replace(loaded.research.breakout, expected_reward_lookback_bars=5)
    study = BreakoutStudy(config, loaded.portfolio)

    candidate = study._evaluate_candidate(  # noqa: SLF001 - exact rule boundary
        _boundary_candles(Decimal("97.5"), expected_high=Decimal("103")),
        6,
        Direction.LONG,
        Decimal("99"),
        Decimal("98"),
        Decimal("2"),
    )

    assert candidate.expected_room_r == Decimal("1")
    assert candidate.reason_codes == (INSUFFICIENT_EXPECTED_ROOM,)


def test_multiple_rejection_reasons_have_stable_rule_order() -> None:
    loaded = load_strategy_config()
    config = replace(loaded.research.breakout, expected_reward_lookback_bars=5)
    study = BreakoutStudy(config, loaded.portfolio)

    candidate = study._evaluate_candidate(  # noqa: SLF001 - combined rule assertion
        _boundary_candles(Decimal("90"), expected_high=Decimal("103")),
        6,
        Direction.LONG,
        Decimal("90"),
        Decimal("95"),
        Decimal("2"),
    )

    assert candidate.reason_codes == (
        TREND_FILTER,
        STOP_TOO_FAR,
        OVEREXTENDED,
        INSUFFICIENT_EXPECTED_ROOM,
    )


def test_horizon_crossing_cutoff_is_excluded_and_oos_values_do_not_affect_result() -> None:
    study = _small_study()
    candles = list(_long_sequence())
    candles[8] = _candle(8, close="25", high="26", low="24")
    assert is_breakout(candles, 8, Direction.LONG, 3)
    original_data = SymbolResearchData(
        symbol="BTCUSDT", candles=tuple(candles), in_sample_count=10
    )

    changed_oos = list(candles)
    for index in range(10, 13):
        changed_oos[index] = _candle(
            index,
            close=str(200 + index),
            high=str(201 + index),
            low=str(199 + index),
        )
    changed_data = SymbolResearchData(
        symbol="BTCUSDT", candles=tuple(changed_oos), in_sample_count=10
    )

    original_result = study.run((original_data,))
    changed_result = study.run((changed_data,))

    assert original_result == changed_result
    reported_times = {
        event.candidate.signal_time
        for event in (*original_result.long_events, *original_result.short_events)
    } | {item.signal_time for item in original_result.rejections}
    assert candles[8].open_time not in reported_times
