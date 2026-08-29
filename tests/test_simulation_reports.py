import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from trading_strategy.research.domain import DataPartition, Direction, ResearchError
from trading_strategy.research.simulation import (
    BreakoutSimulationResult,
    SimulatedTrade,
    SimulationVariantResult,
    StateTransition,
    TradeState,
)
from trading_strategy.research.simulation_reports import (
    build_curve,
    render_reports,
    report_names,
    write_reports,
)
from trading_strategy.research.study import CandidateEvaluation
from trading_strategy.strategy_config import load_strategy_config

START = datetime(2025, 1, 1, tzinfo=UTC)


def _candidate(
    direction: Direction,
    signal_time: datetime,
    symbol: str,
) -> CandidateEvaluation:
    stop = Decimal("90") if direction is Direction.LONG else Decimal("110")
    return CandidateEvaluation(
        symbol=symbol,
        direction=direction,
        signal_index=600,
        signal_time=signal_time,
        entry=Decimal("100"),
        ema_fast=Decimal("101"),
        ema_slow=Decimal("99"),
        atr=Decimal("2"),
        swing_index=598,
        swing_time=signal_time - timedelta(hours=8),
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


def _trade(
    *,
    direction: Direction = Direction.LONG,
    symbol: str = "BTCUSDT",
    signal_offset: int = 0,
    resolution_offset: int = 2,
    net_pnl: Decimal | None = Decimal("10"),
    marked_pnl: Decimal | None = None,
    state: TradeState = TradeState.CLOSED_INITIAL_STOP,
    multiplier: Decimal = Decimal("2"),
) -> SimulatedTrade:
    signal_time = START + timedelta(hours=4 * signal_offset)
    resolution_time = START + timedelta(hours=4 * resolution_offset)
    is_boundary = state is TradeState.OPEN_AT_PARTITION_BOUNDARY
    is_closed = state in {
        TradeState.CLOSED_INITIAL_STOP,
        TradeState.CLOSED_TRAILING_STOP,
    }
    risk = Decimal("25.3125")
    return SimulatedTrade(
        candidate=_candidate(direction, signal_time, symbol),
        trailing_atr_multiplier=multiplier,
        final_state=state,
        entry_time=signal_time + timedelta(hours=4),
        entry_open=Decimal("100"),
        entry_fill=Decimal("100.05"),
        structural_stop=Decimal("90"),
        initial_risk_per_unit=Decimal("10.05"),
        risk_usdt=risk,
        quantity=Decimal("2.51865671641791044776119403"),
        entry_notional_usdt=Decimal("251.9910447761194029850746269"),
        entry_fee_usdt=Decimal("0.1385950746268656716417910448"),
        entry_slippage_cost_usdt=Decimal("0.1259328358208955223880597015"),
        activation_price=Decimal("115.125"),
        breakeven_trigger=Decimal("100.160"),
        activation_time=None,
        position_review_time=None,
        final_active_stop=Decimal("90"),
        favorable_extreme=Decimal("105"),
        exit_time=resolution_time if is_closed else None,
        exit_trigger_stop=Decimal("90") if is_closed else None,
        exit_base_fill=Decimal("90") if is_closed else None,
        exit_fill=Decimal("89.955") if is_closed else None,
        exit_fee_usdt=Decimal("0.124") if is_closed else None,
        exit_slippage_cost_usdt=Decimal("0.113") if is_closed else None,
        gross_pnl_usdt=(net_pnl + Decimal("0.2625950746268656716417910448"))
        if is_closed and net_pnl is not None
        else None,
        net_pnl_usdt=net_pnl if is_closed else None,
        realized_r=(net_pnl / risk)
        if is_closed and net_pnl is not None
        else None,
        boundary_time=resolution_time if is_boundary else None,
        boundary_close=Decimal("105") if is_boundary else None,
        marked_exit_fill=Decimal("104.9475") if is_boundary else None,
        marked_exit_fee_usdt=Decimal("0.145") if is_boundary else None,
        marked_exit_slippage_cost_usdt=Decimal("0.132") if is_boundary else None,
        marked_gross_pnl_usdt=(
            marked_pnl + Decimal("0.2835950746268656716417910448")
            if is_boundary and marked_pnl is not None
            else None
        ),
        marked_net_pnl_usdt=marked_pnl if is_boundary else None,
        marked_r=(marked_pnl / risk)
        if is_boundary and marked_pnl is not None
        else None,
        holding_bars=resolution_offset - signal_offset,
        transitions=(
            StateTransition(
                event="ENTRY_FILLED",
                event_time=signal_time + timedelta(hours=4),
                state=TradeState.INITIAL_STOP_ACTIVE,
                active_stop=Decimal("90"),
            ),
            StateTransition(
                event=(
                    "PARTITION_BOUNDARY_MARK" if is_boundary else "STOP_FILLED"
                ),
                event_time=resolution_time,
                state=state,
                active_stop=Decimal("90"),
            ),
        ),
    )


def _partition() -> DataPartition:
    return DataPartition(
        symbol="BTCUSDT",
        in_sample_count=1000,
        in_sample_start=START,
        in_sample_end=datetime(2025, 11, 30, 20, tzinfo=UTC),
        out_of_sample_count=100,
        out_of_sample_start=datetime(2025, 12, 1, tzinfo=UTC),
        out_of_sample_end=datetime(2025, 12, 17, 12, tzinfo=UTC),
        warmup_rows=540,
        horizon_excluded_rows=84,
        eligible_signal_rows=376,
    )


def _result() -> BreakoutSimulationResult:
    variants = []
    for direction in (Direction.LONG, Direction.SHORT):
        for multiplier in (Decimal("2"), Decimal("2.5"), Decimal("3")):
            variants.append(
                SimulationVariantResult(
                    direction=direction,
                    trailing_atr_multiplier=multiplier,
                    trades=(
                        _trade(direction=direction, multiplier=multiplier),
                        _trade(
                            direction=direction,
                            symbol="ETHUSDT",
                            signal_offset=1,
                            resolution_offset=4,
                            net_pnl=None,
                            marked_pnl=Decimal("5"),
                            state=TradeState.OPEN_AT_PARTITION_BOUNDARY,
                            multiplier=multiplier,
                        ),
                    ),
                )
            )
    return BreakoutSimulationResult(
        symbols=("BTCUSDT",),
        partitions=(_partition(),),
        variants=tuple(variants),
    )


def test_independent_event_curve_drawdown_and_boundary_mark_are_recalculable() -> None:
    trades = (
        _trade(net_pnl=Decimal("100"), resolution_offset=2),
        _trade(
            symbol="ETHUSDT",
            signal_offset=1,
            resolution_offset=3,
            net_pnl=Decimal("-150"),
        ),
        _trade(
            symbol="SOLUSDT",
            signal_offset=2,
            resolution_offset=4,
            net_pnl=None,
            marked_pnl=Decimal("-50"),
            state=TradeState.OPEN_AT_PARTITION_BOUNDARY,
        ),
    )

    curve = build_curve(
        "LONG", Decimal("2"), trades, (_partition(),), Decimal("3375")
    )

    assert [point.point_type for point in curve] == [
        "INITIAL",
        "REALIZED_EXIT",
        "REALIZED_EXIT",
        "BOUNDARY_SNAPSHOT",
    ]
    assert curve[-1].realized_equity_usdt == Decimal("3325")
    assert curve[-1].marked_equity_usdt == Decimal("3275")
    assert max(point.realized_drawdown_usdt for point in curve) == Decimal("150")
    assert max(point.marked_drawdown_usdt for point in curve) == Decimal("200")
    assert curve[-1].marked_drawdown_pct == Decimal("200") / Decimal("3475")


def test_reports_include_all_variants_transitions_metrics_and_sealed_manifest() -> None:
    config = load_strategy_config()

    reports = render_reports(
        _result(),
        config.research.breakout,
        config.research.simulation,
        config.market_data,
        config.portfolio,
    )

    assert tuple(reports) == report_names(config.research.simulation)
    assert "state_transitions" in reports["trades_long_2.csv"].splitlines()[0]
    assert "ENTRY_FILLED" in reports["trades_long_2.csv"]
    comparison = json.loads(reports["comparison.json"])
    manifest = json.loads(reports["manifest.json"])
    assert comparison["partition"] == "IN_SAMPLE"
    assert comparison["directions"]["LONG"]["2"]["accepted_signals"] == 2
    assert comparison["directions"]["SHORT"]["3"]["open_at_boundary"] == 1
    assert comparison["combined"]["2"]["accepted_signals"] == 4
    assert comparison["notes"]["selection_automatic"] is False
    assert manifest["partition"] == "IN_SAMPLE"
    assert manifest["stage1_rule_schema_version"] == "stage1.breakout.v1"
    assert "OOS SEALED — NOT RUN" in manifest["warnings"]
    assert manifest["data"]["BTCUSDT"]["out_of_sample_sealed"] == {
        "end": "2025-12-17T12:00:00Z",
        "row_count": 100,
        "start": "2025-12-01T00:00:00Z",
    }
    assert "outcome" not in reports["manifest.json"].lower()
    assert "performance" not in reports["manifest.json"].lower()


def test_repeated_phase_a_write_is_byte_identical_and_has_atomic_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_strategy_config()
    output_dir = tmp_path / "stage2" / "is"
    args = (
        output_dir,
        _result(),
        config.research.breakout,
        config.research.simulation,
        config.market_data,
        config.portfolio,
    )

    first = write_reports(*args)
    first_bytes = {path.name: path.read_bytes() for path in first.files}
    first_hashes = {
        name: hashlib.sha256(content).hexdigest()
        for name, content in first_bytes.items()
    }
    second = write_reports(*args)
    second_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in second.files
    }
    assert second_hashes == first_hashes
    assert str(tmp_path) not in (output_dir / "manifest.json").read_text(
        encoding="utf-8"
    )

    from trading_strategy.research import simulation_reports

    real_replace = simulation_reports.os.replace
    failed = False

    def fail_once(source, target) -> None:
        nonlocal failed
        source_path = Path(source)
        if (
            not failed
            and source_path.name == "comparison.json"
            and source_path.parent.name.startswith(".stage2-is-report-")
        ):
            failed = True
            raise OSError("forced atomic publish failure")
        real_replace(source, target)

    monkeypatch.setattr(simulation_reports.os, "replace", fail_once)
    with pytest.raises(ResearchError, match="could not be replaced"):
        write_reports(*args)

    assert {
        path.name: path.read_bytes() for path in first.files
    } == first_bytes


def test_stage1_canonical_artifacts_keep_accepted_hashes() -> None:
    root = Path(__file__).resolve().parents[1]
    expected = {
        "long_events.csv": "494755a8285bb76d1435097b8407b44d6460bf267499cf1a1b6b0d6123ce13a2",
        "short_events.csv": "2bd5a340db6c8affe1bc14cb50cbde32929ddf57355974b60dfe7a9313683793",
        "rejections.csv": "e1fb2af9750d4ad918c9ac1e09693e333320acfb48b305951d38eba53d582b8b",
        "summary.json": "14d3f93d0604ebd04f0bfa5045f991370af1f13f4d8c3e16a5ef9877e5ef0812",
        "manifest.json": "2733f2c4f6325ce2fca164e7fed9b16477f8dff20b7661cd5da0bb67a30ecb84",
    }

    actual = {
        name: hashlib.sha256((root / "artifacts" / "stage1" / name).read_bytes()).hexdigest()
        for name in expected
    }

    assert actual == expected
