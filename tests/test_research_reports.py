import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from trading_strategy.research.domain import BarrierOutcome, DataPartition, Direction
from trading_strategy.research.reports import REPORT_NAMES, render_reports, write_reports
from trading_strategy.research.study import (
    TREND_FILTER,
    BreakoutStudyResult,
    CandidateEvaluation,
    EventMetrics,
    EventRecord,
)
from trading_strategy.strategy_config import load_strategy_config

SIGNAL_TIME = datetime(2025, 6, 1, tzinfo=UTC)


def _candidate(
    direction: Direction, *, rejected: bool = False
) -> CandidateEvaluation:
    return CandidateEvaluation(
        symbol="BTCUSDT",
        direction=direction,
        signal_index=600,
        signal_time=SIGNAL_TIME,
        entry=Decimal("100"),
        ema_fast=Decimal("99"),
        ema_slow=Decimal("98"),
        atr=Decimal("2"),
        swing_index=598,
        swing_time=datetime(2025, 5, 31, 16, tzinfo=UTC),
        swing_price=Decimal("96"),
        stop=Decimal("95.5"),
        risk_per_unit=Decimal("4.5"),
        stop_distance_atr=Decimal("2.25"),
        overextension_atr=Decimal("0.5"),
        expected_level=Decimal("110"),
        expected_room_status="LEVEL_AVAILABLE",
        expected_room_r=Decimal("2.222222222222222222222222222"),
        risk_usdt=None if rejected else Decimal("25.3125"),
        theoretical_quantity=None if rejected else Decimal("5.625"),
        theoretical_notional_usdt=None if rejected else Decimal("562.5"),
        reason_codes=(TREND_FILTER,) if rejected else (),
    )


def _result() -> BreakoutStudyResult:
    event = EventRecord(
        candidate=_candidate(Direction.LONG),
        metrics=EventMetrics(
            mfe_r=Decimal("2.5"),
            mae_r=Decimal("0.75"),
            outcome_1r=BarrierOutcome.TARGET_FIRST,
            outcome_2r=BarrierOutcome.AMBIGUOUS,
            horizon_returns_r=(
                (6, Decimal("0.2")),
                (18, Decimal("0.4")),
                (42, Decimal("-0.1")),
                (84, Decimal("1.2")),
            ),
        ),
    )
    return BreakoutStudyResult(
        symbols=("BTCUSDT",),
        partitions=(
            DataPartition(
                symbol="BTCUSDT",
                in_sample_count=1000,
                in_sample_start=datetime(2024, 1, 1, tzinfo=UTC),
                in_sample_end=datetime(2025, 11, 30, 20, tzinfo=UTC),
                out_of_sample_count=100,
                out_of_sample_start=datetime(2025, 12, 1, tzinfo=UTC),
                out_of_sample_end=datetime(2025, 12, 17, 12, tzinfo=UTC),
                warmup_rows=540,
                horizon_excluded_rows=84,
                eligible_signal_rows=376,
            ),
        ),
        long_events=(event,),
        short_events=(),
        rejections=(_candidate(Direction.SHORT, rejected=True),),
    )


def test_reports_are_stably_sorted_and_keep_oos_performance_sealed() -> None:
    loaded = load_strategy_config()

    reports = render_reports(
        _result(), loaded.research.breakout, loaded.portfolio
    )
    repeated = render_reports(
        _result(), loaded.research.breakout, loaded.portfolio
    )

    assert reports == repeated
    manifest = json.loads(reports["manifest.json"])
    summary = json.loads(reports["summary.json"])
    assert manifest["oos_cutoff_utc"] == "2025-12-01T00:00:00Z"
    assert manifest["data"]["BTCUSDT"]["out_of_sample"] == {
        "end": "2025-12-17T12:00:00Z",
        "row_count": 100,
        "start": "2025-12-01T00:00:00Z",
    }
    assert "mfe" not in reports["manifest.json"].lower()
    assert "barrier" not in reports["manifest.json"].lower()
    assert summary["directions"]["LONG"]["accepted_events"] == 1
    assert summary["directions"]["SHORT"]["rejection_counts"] == {
        TREND_FILTER: 1
    }
    assert summary["directions"]["LONG"]["barrier_2r"]["AMBIGUOUS"] == {
        "count": 1,
        "rate": "1",
    }


def test_repeated_report_write_is_byte_identical(tmp_path) -> None:
    loaded = load_strategy_config()
    output_dir = tmp_path / "stage1"
    result = _result()

    first = write_reports(
        output_dir, result, loaded.research.breakout, loaded.portfolio
    )
    first_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in first.files
    }
    (output_dir / "summary.json").write_text("old", encoding="utf-8")
    second = write_reports(
        output_dir, result, loaded.research.breakout, loaded.portfolio
    )
    second_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in second.files
    }

    assert tuple(path.name for path in second.files) == REPORT_NAMES
    assert second_hashes == first_hashes
    assert str(tmp_path) not in (output_dir / "manifest.json").read_text(
        encoding="utf-8"
    )


def test_zero_accepted_events_is_a_valid_deterministic_summary() -> None:
    loaded = load_strategy_config()
    empty = replace(_result(), long_events=(), rejections=())

    reports = render_reports(empty, loaded.research.breakout, loaded.portfolio)
    summary = json.loads(reports["summary.json"])

    assert summary["directions"]["LONG"]["accepted_events"] == 0
    assert summary["directions"]["LONG"]["median_mfe_r"] is None
    assert summary["directions"]["LONG"]["barrier_1r"]["NEITHER"] == {
        "count": 0,
        "rate": "0",
    }
