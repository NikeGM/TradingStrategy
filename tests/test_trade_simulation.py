from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from trading_strategy.research.domain import (
    BarrierOutcome,
    DataPartition,
    Direction,
    ResearchCandle,
    SymbolResearchData,
)
from trading_strategy.research.simulation import (
    BreakoutTradeSimulator,
    TradeState,
    adverse_exit_fill,
    breakeven_stop_trigger,
)
from trading_strategy.research.simulation_reports import render_reports
from trading_strategy.research.study import (
    BreakoutStudyResult,
    CandidateEvaluation,
    EventMetrics,
    EventRecord,
)
from trading_strategy.strategy_config import load_strategy_config

START = datetime(2025, 1, 1, tzinfo=UTC)


def _candle(
    index: int,
    *,
    open_: str = "100",
    high: str = "105",
    low: str = "95",
    close: str = "100",
    symbol: str = "BTCUSDT",
) -> ResearchCandle:
    return ResearchCandle(
        symbol=symbol,
        open_time=START + timedelta(hours=4 * index),
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("1"),
    )


def _event(
    direction: Direction = Direction.LONG,
    *,
    symbol: str = "BTCUSDT",
) -> EventRecord:
    stop = Decimal("90") if direction is Direction.LONG else Decimal("110")
    candidate = CandidateEvaluation(
        symbol=symbol,
        direction=direction,
        signal_index=0,
        signal_time=START,
        entry=Decimal("100"),
        ema_fast=Decimal("101"),
        ema_slow=Decimal("99"),
        atr=Decimal("2"),
        swing_index=0,
        swing_time=START,
        swing_price=stop,
        stop=stop,
        risk_per_unit=Decimal("10"),
        stop_distance_atr=Decimal("5"),
        overextension_atr=Decimal("0.5"),
        expected_level=Decimal("130"),
        expected_room_status="LEVEL_AVAILABLE",
        expected_room_r=Decimal("3"),
        risk_usdt=Decimal("25.3125"),
        theoretical_quantity=Decimal("2.53125"),
        theoretical_notional_usdt=Decimal("253.125"),
        reason_codes=(),
    )
    return EventRecord(
        candidate=candidate,
        metrics=EventMetrics(
            mfe_r=Decimal(0),
            mae_r=Decimal(0),
            outcome_1r=BarrierOutcome.NEITHER,
            outcome_2r=BarrierOutcome.NEITHER,
            horizon_returns_r=((1, Decimal(0)),),
        ),
    )


def _simulator(*, zero_costs: bool = False) -> BreakoutTradeSimulator:
    loaded = load_strategy_config()
    simulation = loaded.research.simulation
    if zero_costs:
        simulation = replace(
            simulation,
            taker_fee_rate=Decimal(0),
            slippage_rate=Decimal(0),
        )
    return BreakoutTradeSimulator(simulation, loaded.portfolio)


def test_next_bar_adverse_entry_and_fixed_risk_use_actual_fill() -> None:
    candles = (
        _candle(0),
        _candle(1, open_="100", high="101", low="95"),
        _candle(2, open_="90", high="91", low="89"),
    )

    trade = _simulator().simulate_event(_event(), candles, Decimal("2"))

    assert trade.entry_time == candles[1].open_time
    assert trade.entry_fill == Decimal("100") * Decimal("1.0005")
    assert trade.structural_stop == Decimal("90")
    assert trade.initial_risk_per_unit == Decimal("10.0500")
    assert trade.quantity is not None
    assert trade.quantity * trade.initial_risk_per_unit == Decimal("25.3125")
    assert trade.final_state is TradeState.CLOSED_INITIAL_STOP


@pytest.mark.parametrize(
    ("direction", "entry_open", "expected_fill"),
    [
        (Direction.LONG, "100", Decimal("100.0500")),
        (Direction.SHORT, "100", Decimal("99.9500")),
    ],
)
def test_entry_slippage_is_adverse_for_both_directions(
    direction: Direction, entry_open: str, expected_fill: Decimal
) -> None:
    candles = (
        _candle(0),
        _candle(1, open_=entry_open, high="105", low="95"),
        _candle(2, open_="100", high="120", low="80"),
    )

    trade = _simulator().simulate_event(
        _event(direction), candles, Decimal("2")
    )

    assert trade.entry_fill == expected_fill


@pytest.mark.parametrize(
    ("direction", "entry_open", "high", "low"),
    [
        (Direction.LONG, "89", "91", "88"),
        (Direction.SHORT, "111", "112", "109"),
    ],
)
def test_gap_through_structural_stop_skips_before_entry(
    direction: Direction, entry_open: str, high: str, low: str
) -> None:
    candles = (
        _candle(0),
        _candle(1, open_=entry_open, high=high, low=low),
    )

    trade = _simulator().simulate_event(
        _event(direction), candles, Decimal("2")
    )

    assert trade.final_state is TradeState.SKIPPED_GAP_THROUGH_STOP
    assert not trade.opened
    assert trade.quantity is None
    assert trade.entry_fee_usdt is None


def test_entry_exit_fees_gap_fill_and_realized_r_are_exact() -> None:
    candles = (
        _candle(0),
        _candle(1, open_="100", high="101", low="95"),
        _candle(2, open_="85", high="90", low="80", close="82"),
    )
    config = load_strategy_config()

    trade = _simulator().simulate_event(_event(), candles, Decimal("2"))

    assert trade.exit_trigger_stop == Decimal("90")
    assert trade.exit_base_fill == Decimal("85")
    assert trade.exit_fill == Decimal("85") * Decimal("0.9995")
    assert trade.exit_fill < trade.exit_trigger_stop
    assert trade.quantity is not None
    assert trade.entry_fee_usdt == (
        trade.quantity
        * trade.entry_fill
        * config.research.simulation.taker_fee_rate
    )
    assert trade.exit_fee_usdt == (
        trade.quantity
        * trade.exit_fill
        * config.research.simulation.taker_fee_rate
    )
    expected_gross = trade.quantity * (trade.exit_fill - trade.entry_fill)
    expected_net = expected_gross - trade.entry_fee_usdt - trade.exit_fee_usdt
    assert trade.gross_pnl_usdt == expected_gross
    assert trade.net_pnl_usdt == expected_net
    assert trade.realized_r == expected_net / Decimal("25.3125")


def test_old_stop_wins_before_same_candle_activation() -> None:
    candles = (
        _candle(0),
        _candle(1, open_="100", high="120", low="89", close="115"),
        _candle(2, open_="115", high="121", low="114"),
    )

    trade = _simulator().simulate_event(_event(), candles, Decimal("2"))

    assert trade.final_state is TradeState.CLOSED_INITIAL_STOP
    assert trade.activation_time is None
    assert all(item.event != "TRAILING_ACTIVATED" for item in trade.transitions)


def test_activation_and_ratchet_apply_only_to_following_bar_and_never_loosen() -> None:
    candles = (
        _candle(0),
        _candle(1, open_="100", high="116", low="91", close="111"),
        _candle(2, open_="113", high="118", low="112.5", close="117"),
        _candle(3, open_="114", high="116", low="113", close="114"),
    )

    trade = _simulator().simulate_event(_event(), candles, Decimal("2"))

    assert trade.final_state is TradeState.CLOSED_TRAILING_STOP
    activation = next(
        item for item in trade.transitions if item.event == "TRAILING_ACTIVATED"
    )
    assert activation.event_time == candles[1].open_time + timedelta(hours=4)
    assert activation.effective_time == candles[2].open_time
    stops = [
        item.active_stop
        for item in trade.transitions
        if item.event in {"TRAILING_ACTIVATED", "TRAILING_RATCHETED"}
    ]
    assert all(stop is not None for stop in stops)
    assert stops == sorted(stops)
    assert trade.exit_time == candles[3].open_time


@pytest.mark.parametrize("direction", [Direction.LONG, Direction.SHORT])
def test_breakeven_trigger_covers_fees_and_slippage(direction: Direction) -> None:
    config = load_strategy_config().research.simulation
    entry_fill = Decimal("100")
    quantity = Decimal("3")
    trigger = breakeven_stop_trigger(
        entry_fill,
        direction,
        config.taker_fee_rate,
        config.slippage_rate,
    )
    exit_fill = adverse_exit_fill(trigger, direction, config.slippage_rate)
    entry_fee = quantity * entry_fill * config.taker_fee_rate
    exit_fee = quantity * exit_fill * config.taker_fee_rate
    gross = quantity * direction.multiplier * (exit_fill - entry_fill)

    assert gross - entry_fee - exit_fee >= Decimal(0)


def test_three_variants_share_signal_atr_but_create_distinct_stops() -> None:
    candles = (
        _candle(0),
        _candle(1, open_="100", high="120", low="95", close="119"),
        _candle(2, open_="119", high="121", low="118", close="120"),
    )
    simulator = _simulator()

    trades = [
        simulator.simulate_event(_event(), candles, multiplier)
        for multiplier in (Decimal("2"), Decimal("2.5"), Decimal("3"))
    ]

    activation_stops = [
        next(
            item.active_stop
            for item in trade.transitions
            if item.event == "TRAILING_ACTIVATED"
        )
        for trade in trades
    ]
    assert activation_stops == [Decimal("116"), Decimal("115.0"), Decimal("114")]
    assert all(trade.candidate.atr == Decimal("2") for trade in trades)


def test_position_review_does_not_close_and_boundary_mark_is_not_realized() -> None:
    candles = (_candle(0),) + tuple(
        _candle(index, high="105", low="95", close="101")
        for index in range(1, 86)
    )

    trade = _simulator().simulate_event(_event(), candles, Decimal("2"))

    assert trade.final_state is TradeState.OPEN_AT_PARTITION_BOUNDARY
    assert trade.position_review_due
    assert trade.position_review_time == candles[84].open_time + timedelta(hours=4)
    assert trade.exit_time is None
    assert trade.net_pnl_usdt is None
    assert trade.realized_r is None
    assert trade.marked_net_pnl_usdt is not None
    assert trade.marked_r is not None
    assert trade.holding_bars == 85


def test_long_short_state_machine_is_symmetric_without_costs() -> None:
    long_candles = (
        _candle(0),
        _candle(1, high="116", low="95", close="112"),
        _candle(2, open_="112", high="114", low="111", close="112"),
    )
    short_candles = tuple(
        ResearchCandle(
            symbol=candle.symbol,
            open_time=candle.open_time,
            open=Decimal("200") - candle.open,
            high=Decimal("200") - candle.low,
            low=Decimal("200") - candle.high,
            close=Decimal("200") - candle.close,
            volume=candle.volume,
        )
        for candle in long_candles
    )
    simulator = _simulator(zero_costs=True)

    long_trade = simulator.simulate_event(
        _event(Direction.LONG), long_candles, Decimal("2")
    )
    short_trade = simulator.simulate_event(
        _event(Direction.SHORT), short_candles, Decimal("2")
    )

    assert short_trade.final_state is long_trade.final_state
    assert short_trade.initial_risk_per_unit == long_trade.initial_risk_per_unit
    assert short_trade.quantity == long_trade.quantity
    assert short_trade.net_pnl_usdt == long_trade.net_pnl_usdt
    assert short_trade.realized_r == long_trade.realized_r


def test_changing_sealed_oos_values_cannot_change_simulation_result() -> None:
    in_sample = (
        _candle(0),
        _candle(1, high="101", low="95"),
        _candle(2, open_="90", high="91", low="89"),
    )
    original = SymbolResearchData(
        symbol="BTCUSDT",
        candles=(*in_sample, _candle(3, open_="1000", high="1100", low="900")),
        in_sample_count=3,
    )
    changed = SymbolResearchData(
        symbol="BTCUSDT",
        candles=(*in_sample, _candle(3, open_="1", high="2", low="0.5")),
        in_sample_count=3,
    )
    partition = DataPartition(
        symbol="BTCUSDT",
        in_sample_count=3,
        in_sample_start=in_sample[0].open_time,
        in_sample_end=in_sample[-1].open_time,
        out_of_sample_count=1,
        out_of_sample_start=original.out_of_sample[0].open_time,
        out_of_sample_end=original.out_of_sample[0].open_time,
        warmup_rows=0,
        horizon_excluded_rows=0,
        eligible_signal_rows=1,
    )
    event = _event()
    stage1 = BreakoutStudyResult(
        symbols=("BTCUSDT",),
        partitions=(partition,),
        long_events=(event,),
        short_events=(),
        rejections=(),
    )
    simulator = _simulator()
    original_result = simulator.run((original,), stage1)
    changed_result = simulator.run((changed,), stage1)
    config = load_strategy_config()

    assert original_result == changed_result
    assert render_reports(
        original_result,
        config.research.breakout,
        config.research.simulation,
        config.market_data,
        config.portfolio,
    ) == render_reports(
        changed_result,
        config.research.breakout,
        config.research.simulation,
        config.market_data,
        config.portfolio,
    )
