"""Deterministic CSV/JSON artifacts for the sealed Stage 1 event study."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from trading_strategy.research.domain import BarrierOutcome, Direction, ResearchError
from trading_strategy.research.study import (
    BreakoutStudyResult,
    CandidateEvaluation,
    EventRecord,
)
from trading_strategy.strategy_config import BreakoutResearchConfig, PortfolioConfig

SCHEMA_VERSION = "stage1.breakout.v1"
REPORT_NAMES = (
    "long_events.csv",
    "short_events.csv",
    "rejections.csv",
    "summary.json",
    "manifest.json",
)

EVENT_FIELDS = (
    "symbol",
    "direction",
    "signal_time",
    "entry",
    "ema_fast",
    "ema_slow",
    "atr",
    "swing_time",
    "swing_price",
    "stop",
    "risk_per_unit",
    "stop_distance_atr",
    "overextension_atr",
    "expected_level",
    "expected_room_status",
    "expected_room_r",
    "risk_usdt",
    "theoretical_quantity",
    "theoretical_notional_usdt",
    "mfe_r",
    "mae_r",
    "outcome_1r",
    "outcome_2r",
    "return_6_bars_r",
    "return_18_bars_r",
    "return_42_bars_r",
    "return_84_bars_r",
)

REJECTION_FIELDS = (
    "symbol",
    "direction",
    "signal_time",
    "entry",
    "ema_fast",
    "ema_slow",
    "atr",
    "swing_time",
    "swing_price",
    "stop",
    "risk_per_unit",
    "stop_distance_atr",
    "overextension_atr",
    "expected_level",
    "expected_room_status",
    "expected_room_r",
    "reason_codes",
)


@dataclass(frozen=True, slots=True)
class ArtifactPaths:
    output_dir: Path

    @property
    def files(self) -> tuple[Path, ...]:
        return tuple(self.output_dir / name for name in REPORT_NAMES)


def format_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _candidate_values(candidate: CandidateEvaluation) -> dict[str, str | None]:
    return {
        "symbol": candidate.symbol,
        "direction": candidate.direction.value,
        "signal_time": format_time(candidate.signal_time),
        "entry": format_decimal(candidate.entry),
        "ema_fast": format_decimal(candidate.ema_fast),
        "ema_slow": format_decimal(candidate.ema_slow),
        "atr": format_decimal(candidate.atr),
        "swing_time": format_time(candidate.swing_time),
        "swing_price": format_decimal(candidate.swing_price),
        "stop": format_decimal(candidate.stop),
        "risk_per_unit": format_decimal(candidate.risk_per_unit),
        "stop_distance_atr": format_decimal(candidate.stop_distance_atr),
        "overextension_atr": format_decimal(candidate.overextension_atr),
        "expected_level": format_decimal(candidate.expected_level),
        "expected_room_status": candidate.expected_room_status,
        "expected_room_r": format_decimal(candidate.expected_room_r),
        "risk_usdt": format_decimal(candidate.risk_usdt),
        "theoretical_quantity": format_decimal(candidate.theoretical_quantity),
        "theoretical_notional_usdt": format_decimal(
            candidate.theoretical_notional_usdt
        ),
    }


def _event_row(event: EventRecord) -> dict[str, str | None]:
    row = _candidate_values(event.candidate)
    returns = dict(event.metrics.horizon_returns_r)
    row.update(
        {
            "mfe_r": format_decimal(event.metrics.mfe_r),
            "mae_r": format_decimal(event.metrics.mae_r),
            "outcome_1r": event.metrics.outcome_1r.value,
            "outcome_2r": event.metrics.outcome_2r.value,
            "return_6_bars_r": format_decimal(returns[6]),
            "return_18_bars_r": format_decimal(returns[18]),
            "return_42_bars_r": format_decimal(returns[42]),
            "return_84_bars_r": format_decimal(returns[84]),
        }
    )
    return row


def _csv_text(fields: Sequence[str], rows: Iterable[dict[str, object]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _mean(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, start=Decimal(0)) / Decimal(len(values))


def _median(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal(2)


def _rate(count: int, total: int) -> str:
    return format_decimal(Decimal(count) / Decimal(total)) if total else "0"


def _basic_counts(
    direction: Direction,
    events: Sequence[EventRecord],
    rejections: Sequence[CandidateEvaluation],
) -> dict[str, object]:
    selected_events = [
        event for event in events if event.candidate.direction is direction
    ]
    selected_rejections = [
        item for item in rejections if item.direction is direction
    ]
    reason_counts = Counter(
        reason for item in selected_rejections for reason in item.reason_codes
    )
    return {
        "accepted_events": len(selected_events),
        "breakout_candidates": len(selected_events) + len(selected_rejections),
        "rejected_events": len(selected_rejections),
        "rejection_counts": dict(sorted(reason_counts.items())),
    }


def _direction_summary(
    direction: Direction,
    events: Sequence[EventRecord],
    rejections: Sequence[CandidateEvaluation],
    symbols: Sequence[str],
    horizons: Sequence[int],
) -> dict[str, object]:
    selected_events = [
        event for event in events if event.candidate.direction is direction
    ]
    selected_rejections = [
        item for item in rejections if item.direction is direction
    ]
    total = len(selected_events)

    def barrier_summary(field: str) -> dict[str, object]:
        counts = Counter(getattr(event.metrics, field).value for event in selected_events)
        return {
            outcome.value: {
                "count": counts[outcome.value],
                "rate": _rate(counts[outcome.value], total),
            }
            for outcome in BarrierOutcome
        }

    horizon_summary: dict[str, object] = {}
    for horizon in horizons:
        values = [
            dict(event.metrics.horizon_returns_r)[horizon]
            for event in selected_events
        ]
        horizon_summary[str(horizon)] = {
            "count": len(values),
            "mean_r": format_decimal(_mean(values)),
            "median_r": format_decimal(_median(values)),
            "positive_rate": _rate(sum(value > 0 for value in values), len(values)),
        }

    by_symbol: dict[str, object] = {}
    for symbol in sorted(symbols):
        symbol_events = [
            event for event in selected_events if event.candidate.symbol == symbol
        ]
        symbol_rejections = [
            item for item in selected_rejections if item.symbol == symbol
        ]
        by_symbol[symbol] = _basic_counts(
            direction, symbol_events, symbol_rejections
        )

    summary = _basic_counts(direction, selected_events, selected_rejections)
    summary.update(
        {
            "barrier_1r": barrier_summary("outcome_1r"),
            "barrier_2r": barrier_summary("outcome_2r"),
            "by_symbol": by_symbol,
            "horizon_returns_r": horizon_summary,
            "median_mae_r": format_decimal(
                _median([event.metrics.mae_r for event in selected_events])
            ),
            "median_mfe_r": format_decimal(
                _median([event.metrics.mfe_r for event in selected_events])
            ),
        }
    )
    return summary


def build_summary(
    result: BreakoutStudyResult, config: BreakoutResearchConfig
) -> dict[str, object]:
    events = (*result.long_events, *result.short_events)
    return {
        "directions": {
            "LONG": _direction_summary(
                Direction.LONG,
                events,
                result.rejections,
                result.symbols,
                config.horizon_bars,
            ),
            "SHORT": _direction_summary(
                Direction.SHORT,
                events,
                result.rejections,
                result.symbols,
                config.horizon_bars,
            ),
        },
        "notes": {
            "costs_included": False,
            "overlapping_events_suppressed": False,
            "scope": "IN_SAMPLE_ONLY",
        },
        "schema_version": SCHEMA_VERSION,
    }


def _config_snapshot(
    config: BreakoutResearchConfig, portfolio: PortfolioConfig
) -> dict[str, object]:
    return {
        "atr_buffer": format_decimal(config.atr_buffer),
        "atr_period": config.atr_period,
        "breakout_lookback_bars": config.breakout_lookback_bars,
        "ema_fast_period": config.ema_fast_period,
        "ema_slow_period": config.ema_slow_period,
        "event_horizon_bars": config.event_horizon_bars,
        "expected_reward_lookback_bars": config.expected_reward_lookback_bars,
        "horizon_bars": list(config.horizon_bars),
        "max_overextension_atr": format_decimal(config.max_overextension_atr),
        "max_stop_atr": format_decimal(config.max_stop_atr),
        "min_expected_reward_r": format_decimal(config.min_expected_reward_r),
        "min_stop_atr": format_decimal(config.min_stop_atr),
        "oos_start_utc": format_time(config.oos_start_utc),
        "portfolio_capital_usdt": format_decimal(portfolio.capital_usdt),
        "risk_per_trade": format_decimal(portfolio.risk_per_trade),
        "swing_left_bars": config.swing_left_bars,
        "swing_right_bars": config.swing_right_bars,
        "swing_search_bars": config.swing_search_bars,
    }


def build_manifest(
    result: BreakoutStudyResult,
    config: BreakoutResearchConfig,
    portfolio: PortfolioConfig,
) -> dict[str, object]:
    data = {
        partition.symbol: {
            "in_sample": {
                "end": format_time(partition.in_sample_end),
                "row_count": partition.in_sample_count,
                "start": format_time(partition.in_sample_start),
            },
            "out_of_sample": {
                "end": format_time(partition.out_of_sample_end),
                "row_count": partition.out_of_sample_count,
                "start": format_time(partition.out_of_sample_start),
            },
            "technical_counters": {
                "eligible_signal_rows": partition.eligible_signal_rows,
                "horizon_excluded_rows": partition.horizon_excluded_rows,
                "warmup_rows": partition.warmup_rows,
            },
        }
        for partition in sorted(result.partitions, key=lambda item: item.symbol)
    }
    return {
        "data": data,
        "oos_cutoff_utc": format_time(config.oos_start_utc),
        "oos_warning": (
            "Out-of-sample performance is sealed and was not calculated or included."
        ),
        "parameters": _config_snapshot(config, portfolio),
        "schema_version": SCHEMA_VERSION,
        "symbols": list(result.symbols),
    }


def render_reports(
    result: BreakoutStudyResult,
    config: BreakoutResearchConfig,
    portfolio: PortfolioConfig,
) -> dict[str, str]:
    long_rows = [_event_row(event) for event in result.long_events]
    short_rows = [_event_row(event) for event in result.short_events]
    rejection_rows: list[dict[str, object]] = []
    for candidate in result.rejections:
        values = _candidate_values(candidate)
        values["reason_codes"] = "|".join(candidate.reason_codes)
        rejection_rows.append({field: values.get(field) for field in REJECTION_FIELDS})
    summary = build_summary(result, config)
    manifest = build_manifest(result, config, portfolio)
    return {
        "long_events.csv": _csv_text(EVENT_FIELDS, long_rows),
        "short_events.csv": _csv_text(EVENT_FIELDS, short_rows),
        "rejections.csv": _csv_text(REJECTION_FIELDS, rejection_rows),
        "summary.json": json.dumps(
            summary, ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
        "manifest.json": json.dumps(
            manifest, ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
    }


def write_reports(
    output_dir: Path,
    result: BreakoutStudyResult,
    config: BreakoutResearchConfig,
    portfolio: PortfolioConfig,
) -> ArtifactPaths:
    """Stage the complete report set before replacing any prior report file."""

    contents = render_reports(result, config, portfolio)
    output_dir = Path(output_dir)
    if output_dir.exists() and not output_dir.is_dir():
        raise ResearchError(f"output path is not a directory: {output_dir}")
    parent = output_dir.parent
    staging: Path | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".stage1-report-", dir=parent))
        backup = Path(tempfile.mkdtemp(prefix=".stage1-backup-", dir=parent))
    except OSError as exc:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise ResearchError(f"report staging directory could not be created: {exc}") from exc
    installed: list[str] = []
    moved_old: list[str] = []
    try:
        for name in REPORT_NAMES:
            (staging / name).write_text(contents[name], encoding="utf-8", newline="")
        output_dir.mkdir(parents=True, exist_ok=True)
        for name in REPORT_NAMES:
            target = output_dir / name
            if target.exists():
                os.replace(target, backup / name)
                moved_old.append(name)
            os.replace(staging / name, target)
            installed.append(name)
    except OSError as exc:
        for name in reversed(installed):
            target = output_dir / name
            if target.exists():
                target.unlink()
        for name in moved_old:
            saved = backup / name
            if saved.exists():
                os.replace(saved, output_dir / name)
        raise ResearchError(f"report files could not be replaced: {exc}") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
    return ArtifactPaths(output_dir=output_dir)
