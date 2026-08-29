"""Deterministic Phase A trade, curve, comparison, and manifest artifacts."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from trading_strategy.research.domain import DataPartition, Direction, ResearchError
from trading_strategy.research.reports import (
    SCHEMA_VERSION as STAGE1_SCHEMA_VERSION,
)
from trading_strategy.research.reports import format_decimal, format_time
from trading_strategy.research.simulation import (
    BreakoutSimulationResult,
    SimulatedTrade,
    TradeState,
)
from trading_strategy.strategy_config import (
    BreakoutResearchConfig,
    MarketDataConfig,
    PortfolioConfig,
    SimulationResearchConfig,
)

SCHEMA_VERSION = "stage2.breakout_simulation.phase_a.v1"

TRADE_FIELDS = (
    "symbol",
    "direction",
    "trailing_atr_multiplier",
    "signal_time",
    "signal_close",
    "signal_atr",
    "structural_stop",
    "entry_time",
    "entry_open",
    "entry_fill",
    "initial_risk_per_unit",
    "risk_usdt",
    "quantity",
    "entry_notional_usdt",
    "entry_fee_usdt",
    "entry_slippage_cost_usdt",
    "activation_price",
    "breakeven_trigger",
    "activation_time",
    "position_review_due",
    "position_review_time",
    "favorable_extreme",
    "final_active_stop",
    "final_state",
    "exit_time",
    "exit_trigger_stop",
    "exit_base_fill",
    "exit_fill",
    "exit_fee_usdt",
    "exit_slippage_cost_usdt",
    "gross_pnl_usdt",
    "net_pnl_usdt",
    "realized_r",
    "boundary_time",
    "boundary_close",
    "marked_exit_fill",
    "marked_exit_fee_usdt",
    "marked_exit_slippage_cost_usdt",
    "marked_gross_pnl_usdt",
    "marked_net_pnl_usdt",
    "marked_r",
    "holding_bars",
    "estimated_slippage_cost_usdt",
    "state_transitions",
)

CURVE_FIELDS = (
    "view",
    "trailing_atr_multiplier",
    "point_index",
    "point_type",
    "resolution_time",
    "symbol",
    "signal_time",
    "pnl_delta_usdt",
    "realized_equity_usdt",
    "marked_equity_usdt",
    "realized_running_peak_usdt",
    "realized_drawdown_usdt",
    "realized_drawdown_pct",
    "marked_running_peak_usdt",
    "marked_drawdown_usdt",
    "marked_drawdown_pct",
)


@dataclass(frozen=True, slots=True)
class SimulationArtifactPaths:
    output_dir: Path
    names: tuple[str, ...]

    @property
    def files(self) -> tuple[Path, ...]:
        return tuple(self.output_dir / name for name in self.names)


@dataclass(frozen=True, slots=True)
class CurvePoint:
    view: str
    multiplier: Decimal
    point_index: int
    point_type: str
    resolution_time: datetime
    symbol: str | None
    signal_time: datetime | None
    pnl_delta_usdt: Decimal
    realized_equity_usdt: Decimal
    marked_equity_usdt: Decimal
    realized_running_peak_usdt: Decimal
    realized_drawdown_usdt: Decimal
    realized_drawdown_pct: Decimal
    marked_running_peak_usdt: Decimal
    marked_drawdown_usdt: Decimal
    marked_drawdown_pct: Decimal


def multiplier_key(value: Decimal) -> str:
    rendered = format_decimal(value)
    if rendered is None:  # pragma: no cover - Decimal cannot render as None
        raise ValueError("multiplier must be present")
    return rendered


def multiplier_slug(value: Decimal) -> str:
    return multiplier_key(value).replace(".", "_")


def report_names(config: SimulationResearchConfig) -> tuple[str, ...]:
    trade_names = tuple(
        f"trades_{direction.value.lower()}_{multiplier_slug(multiplier)}.csv"
        for direction in (Direction.LONG, Direction.SHORT)
        for multiplier in config.trailing_atr_multipliers
    )
    return (*trade_names, "curves.csv", "comparison.json", "manifest.json")


def _csv_text(fields: Sequence[str], rows: Iterable[dict[str, object]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _median(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal(2)


def _mean(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, start=Decimal(0)) / Decimal(len(values))


def _rate(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "0"
    value = format_decimal(Decimal(numerator) / Decimal(denominator))
    return value if value is not None else "0"


def _transition_json(trade: SimulatedTrade) -> str:
    transitions = [
        {
            "active_stop": format_decimal(item.active_stop),
            "effective_time": format_time(item.effective_time),
            "event": item.event,
            "event_time": format_time(item.event_time),
            "favorable_extreme": format_decimal(item.favorable_extreme),
            "state": item.state.value,
        }
        for item in trade.transitions
    ]
    return json.dumps(
        transitions,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _estimated_slippage_cost(trade: SimulatedTrade) -> Decimal | None:
    if not trade.opened or trade.entry_slippage_cost_usdt is None:
        return None
    exit_cost = (
        trade.exit_slippage_cost_usdt
        if trade.exit_slippage_cost_usdt is not None
        else trade.marked_exit_slippage_cost_usdt
    )
    return trade.entry_slippage_cost_usdt + (exit_cost or Decimal(0))


def trade_row(trade: SimulatedTrade) -> dict[str, object]:
    return {
        "symbol": trade.candidate.symbol,
        "direction": trade.candidate.direction.value,
        "trailing_atr_multiplier": format_decimal(
            trade.trailing_atr_multiplier
        ),
        "signal_time": format_time(trade.candidate.signal_time),
        "signal_close": format_decimal(trade.candidate.entry),
        "signal_atr": format_decimal(trade.candidate.atr),
        "structural_stop": format_decimal(trade.structural_stop),
        "entry_time": format_time(trade.entry_time),
        "entry_open": format_decimal(trade.entry_open),
        "entry_fill": format_decimal(trade.entry_fill),
        "initial_risk_per_unit": format_decimal(trade.initial_risk_per_unit),
        "risk_usdt": format_decimal(trade.risk_usdt),
        "quantity": format_decimal(trade.quantity),
        "entry_notional_usdt": format_decimal(trade.entry_notional_usdt),
        "entry_fee_usdt": format_decimal(trade.entry_fee_usdt),
        "entry_slippage_cost_usdt": format_decimal(
            trade.entry_slippage_cost_usdt
        ),
        "activation_price": format_decimal(trade.activation_price),
        "breakeven_trigger": format_decimal(trade.breakeven_trigger),
        "activation_time": format_time(trade.activation_time),
        "position_review_due": str(trade.position_review_due).lower(),
        "position_review_time": format_time(trade.position_review_time),
        "favorable_extreme": format_decimal(trade.favorable_extreme),
        "final_active_stop": format_decimal(trade.final_active_stop),
        "final_state": trade.final_state.value,
        "exit_time": format_time(trade.exit_time),
        "exit_trigger_stop": format_decimal(trade.exit_trigger_stop),
        "exit_base_fill": format_decimal(trade.exit_base_fill),
        "exit_fill": format_decimal(trade.exit_fill),
        "exit_fee_usdt": format_decimal(trade.exit_fee_usdt),
        "exit_slippage_cost_usdt": format_decimal(
            trade.exit_slippage_cost_usdt
        ),
        "gross_pnl_usdt": format_decimal(trade.gross_pnl_usdt),
        "net_pnl_usdt": format_decimal(trade.net_pnl_usdt),
        "realized_r": format_decimal(trade.realized_r),
        "boundary_time": format_time(trade.boundary_time),
        "boundary_close": format_decimal(trade.boundary_close),
        "marked_exit_fill": format_decimal(trade.marked_exit_fill),
        "marked_exit_fee_usdt": format_decimal(trade.marked_exit_fee_usdt),
        "marked_exit_slippage_cost_usdt": format_decimal(
            trade.marked_exit_slippage_cost_usdt
        ),
        "marked_gross_pnl_usdt": format_decimal(
            trade.marked_gross_pnl_usdt
        ),
        "marked_net_pnl_usdt": format_decimal(trade.marked_net_pnl_usdt),
        "marked_r": format_decimal(trade.marked_r),
        "holding_bars": trade.holding_bars,
        "estimated_slippage_cost_usdt": format_decimal(
            _estimated_slippage_cost(trade)
        ),
        "state_transitions": _transition_json(trade),
    }


def build_curve(
    view: str,
    multiplier: Decimal,
    trades: Sequence[SimulatedTrade],
    partitions: Sequence[DataPartition],
    initial_equity: Decimal,
) -> tuple[CurvePoint, ...]:
    start_time = min(partition.in_sample_start for partition in partitions)
    boundary_time = max(
        partition.in_sample_end + timedelta(hours=4) for partition in partitions
    )
    realized_equity = initial_equity
    marked_equity = initial_equity
    realized_peak = initial_equity
    marked_peak = initial_equity
    points: list[CurvePoint] = []

    def append_point(
        point_type: str,
        resolution_time: datetime,
        pnl_delta: Decimal,
        *,
        symbol: str | None = None,
        signal_time: datetime | None = None,
        marked_delta: Decimal | None = None,
    ) -> None:
        nonlocal realized_equity, marked_equity, realized_peak, marked_peak
        realized_equity += pnl_delta
        marked_equity += pnl_delta if marked_delta is None else marked_delta
        realized_peak = max(realized_peak, realized_equity)
        marked_peak = max(marked_peak, marked_equity)
        realized_drawdown = realized_peak - realized_equity
        marked_drawdown = marked_peak - marked_equity
        points.append(
            CurvePoint(
                view=view,
                multiplier=multiplier,
                point_index=len(points),
                point_type=point_type,
                resolution_time=resolution_time,
                symbol=symbol,
                signal_time=signal_time,
                pnl_delta_usdt=(
                    pnl_delta if marked_delta is None else marked_delta
                ),
                realized_equity_usdt=realized_equity,
                marked_equity_usdt=marked_equity,
                realized_running_peak_usdt=realized_peak,
                realized_drawdown_usdt=realized_drawdown,
                realized_drawdown_pct=realized_drawdown / realized_peak,
                marked_running_peak_usdt=marked_peak,
                marked_drawdown_usdt=marked_drawdown,
                marked_drawdown_pct=marked_drawdown / marked_peak,
            )
        )

    append_point("INITIAL", start_time, Decimal(0))
    closed = sorted(
        (trade for trade in trades if trade.closed),
        key=lambda trade: (
            trade.resolution_time,
            trade.candidate.symbol,
            trade.candidate.signal_time,
        ),
    )
    for trade in closed:
        if trade.net_pnl_usdt is None:
            raise ResearchError("closed trade is missing net PnL")
        append_point(
            "REALIZED_EXIT",
            trade.resolution_time,
            trade.net_pnl_usdt,
            symbol=trade.candidate.symbol,
            signal_time=trade.candidate.signal_time,
        )
    boundary_marks = [
        trade.marked_net_pnl_usdt
        for trade in trades
        if trade.final_state is TradeState.OPEN_AT_PARTITION_BOUNDARY
    ]
    if any(value is None for value in boundary_marks):
        raise ResearchError("boundary-open trade is missing marked PnL")
    marked_delta = sum(
        (value for value in boundary_marks if value is not None),
        start=Decimal(0),
    )
    append_point(
        "BOUNDARY_SNAPSHOT",
        boundary_time,
        Decimal(0),
        marked_delta=marked_delta,
    )
    return tuple(points)


def _curve_row(point: CurvePoint) -> dict[str, object]:
    return {
        "view": point.view,
        "trailing_atr_multiplier": format_decimal(point.multiplier),
        "point_index": point.point_index,
        "point_type": point.point_type,
        "resolution_time": format_time(point.resolution_time),
        "symbol": point.symbol,
        "signal_time": format_time(point.signal_time),
        "pnl_delta_usdt": format_decimal(point.pnl_delta_usdt),
        "realized_equity_usdt": format_decimal(point.realized_equity_usdt),
        "marked_equity_usdt": format_decimal(point.marked_equity_usdt),
        "realized_running_peak_usdt": format_decimal(
            point.realized_running_peak_usdt
        ),
        "realized_drawdown_usdt": format_decimal(point.realized_drawdown_usdt),
        "realized_drawdown_pct": format_decimal(point.realized_drawdown_pct),
        "marked_running_peak_usdt": format_decimal(
            point.marked_running_peak_usdt
        ),
        "marked_drawdown_usdt": format_decimal(point.marked_drawdown_usdt),
        "marked_drawdown_pct": format_decimal(point.marked_drawdown_pct),
    }


def _metrics(
    trades: Sequence[SimulatedTrade],
    curve: Sequence[CurvePoint],
) -> dict[str, object]:
    opened = [trade for trade in trades if trade.opened]
    closed = [trade for trade in trades if trade.closed]
    boundary_open = [
        trade
        for trade in trades
        if trade.final_state is TradeState.OPEN_AT_PARTITION_BOUNDARY
    ]
    realized_values = [
        trade.realized_r for trade in closed if trade.realized_r is not None
    ]
    marked_values = [
        trade.marked_r for trade in boundary_open if trade.marked_r is not None
    ]
    net_values = [
        trade.net_pnl_usdt for trade in closed if trade.net_pnl_usdt is not None
    ]
    wins = [value for value in net_values if value > 0]
    losses = [value for value in net_values if value < 0]
    profit_factor = (
        sum(wins, start=Decimal(0)) / abs(sum(losses, start=Decimal(0)))
        if losses
        else None
    )
    final = curve[-1]
    max_realized_dd = max(
        curve, key=lambda point: point.realized_drawdown_usdt
    )
    max_marked_dd = max(curve, key=lambda point: point.marked_drawdown_usdt)

    def total(field: str, selected: Sequence[SimulatedTrade]) -> Decimal:
        return sum(
            (
                value
                for trade in selected
                if (value := getattr(trade, field)) is not None
            ),
            start=Decimal(0),
        )

    return {
        "accepted_signals": len(trades),
        "boundary_open_entry_fees_usdt": format_decimal(
            total("entry_fee_usdt", boundary_open)
        ),
        "closed_trades": len(closed),
        "entry_fees_usdt": format_decimal(total("entry_fee_usdt", opened)),
        "estimated_slippage_cost_usdt": format_decimal(
            sum(
                (
                    value
                    for trade in opened
                    if (value := _estimated_slippage_cost(trade)) is not None
                ),
                start=Decimal(0),
            )
        ),
        "exit_fees_usdt": format_decimal(total("exit_fee_usdt", closed)),
        "final_marked_equity_usdt": format_decimal(final.marked_equity_usdt),
        "final_realized_equity_usdt": format_decimal(
            final.realized_equity_usdt
        ),
        "gross_pnl_usdt": format_decimal(total("gross_pnl_usdt", closed)),
        "initial_stop_exits": sum(
            trade.final_state is TradeState.CLOSED_INITIAL_STOP for trade in trades
        ),
        "marked_exit_fees_usdt": format_decimal(
            total("marked_exit_fee_usdt", boundary_open)
        ),
        "marked_gross_pnl_usdt": format_decimal(
            total("marked_gross_pnl_usdt", boundary_open)
        ),
        "marked_net_pnl_usdt": format_decimal(
            total("marked_net_pnl_usdt", boundary_open)
        ),
        "max_marked_drawdown_pct": format_decimal(
            max_marked_dd.marked_drawdown_pct
        ),
        "max_marked_drawdown_usdt": format_decimal(
            max_marked_dd.marked_drawdown_usdt
        ),
        "max_realized_drawdown_pct": format_decimal(
            max_realized_dd.realized_drawdown_pct
        ),
        "max_realized_drawdown_usdt": format_decimal(
            max_realized_dd.realized_drawdown_usdt
        ),
        "mean_marked_r": format_decimal(_mean(marked_values)),
        "mean_realized_r": format_decimal(_mean(realized_values)),
        "median_holding_bars_closed": format_decimal(
            _median([Decimal(trade.holding_bars) for trade in closed])
        ),
        "median_marked_r": format_decimal(_median(marked_values)),
        "median_realized_r": format_decimal(_median(realized_values)),
        "net_pnl_usdt": format_decimal(total("net_pnl_usdt", closed)),
        "open_at_boundary": len(boundary_open),
        "opened_trades": len(opened),
        "position_review_count": sum(trade.position_review_due for trade in opened),
        "profit_factor_after_costs": format_decimal(profit_factor),
        "realized_entry_fees_usdt": format_decimal(
            total("entry_fee_usdt", closed)
        ),
        "skipped_gap_through_stop": sum(not trade.opened for trade in trades),
        "trailing_stop_exits": sum(
            trade.final_state is TradeState.CLOSED_TRAILING_STOP for trade in trades
        ),
        "win_rate_after_costs": _rate(len(wins), len(closed)),
    }


def _breakout_parameters(config: BreakoutResearchConfig) -> dict[str, object]:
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
        "swing_left_bars": config.swing_left_bars,
        "swing_right_bars": config.swing_right_bars,
        "swing_search_bars": config.swing_search_bars,
    }


def _market_data_parameters(config: MarketDataConfig) -> dict[str, object]:
    return {
        "category": config.category,
        "exchange": config.exchange,
        "history_years": config.history_years,
        "timeframe": config.timeframe,
        "universe": list(config.universe),
    }


def _portfolio_parameters(config: PortfolioConfig) -> dict[str, object]:
    return {
        "capital_usdt": format_decimal(config.capital_usdt),
        "max_cluster_risk": format_decimal(config.max_cluster_risk),
        "max_open_futures_risk": format_decimal(config.max_open_futures_risk),
        "max_positions": config.max_positions,
        "risk_per_trade": format_decimal(config.risk_per_trade),
    }


def _simulation_parameters(config: SimulationResearchConfig) -> dict[str, object]:
    return {
        "position_review_bars": config.position_review_bars,
        "slippage_rate": format_decimal(config.slippage_rate),
        "taker_fee_rate": format_decimal(config.taker_fee_rate),
        "trailing_activation_r": format_decimal(config.trailing_activation_r),
        "trailing_atr_multipliers": [
            format_decimal(value) for value in config.trailing_atr_multipliers
        ],
    }


def build_manifest(
    result: BreakoutSimulationResult,
    breakout_config: BreakoutResearchConfig,
    simulation_config: SimulationResearchConfig,
    market_data_config: MarketDataConfig,
    portfolio: PortfolioConfig,
) -> dict[str, object]:
    data = {
        partition.symbol: {
            "in_sample": {
                "end": format_time(partition.in_sample_end),
                "row_count": partition.in_sample_count,
                "start": format_time(partition.in_sample_start),
            },
            "out_of_sample_sealed": {
                "end": format_time(partition.out_of_sample_end),
                "row_count": partition.out_of_sample_count,
                "start": format_time(partition.out_of_sample_start),
            },
        }
        for partition in sorted(result.partitions, key=lambda item: item.symbol)
    }
    return {
        "data": data,
        "oos_cutoff_utc": format_time(breakout_config.oos_start_utc),
        "parameters": {
            "breakout": _breakout_parameters(breakout_config),
            "market_data": _market_data_parameters(market_data_config),
            "portfolio": _portfolio_parameters(portfolio),
            "simulation": _simulation_parameters(simulation_config),
        },
        "partition": "IN_SAMPLE",
        "schema_version": SCHEMA_VERSION,
        "stage1_rule_schema_version": STAGE1_SCHEMA_VERSION,
        "symbols": list(result.symbols),
        "warnings": [
            "OOS SEALED — NOT RUN",
            (
                "Independent-event cohort curve; overlapping events are not "
                "suppressed and this is not executable portfolio equity."
            ),
            (
                "Funding is excluded; leverage, margin, liquidation, lot-size "
                "rounding, and portfolio constraints are not modeled."
            ),
        ],
    }


def render_reports(
    result: BreakoutSimulationResult,
    breakout_config: BreakoutResearchConfig,
    simulation_config: SimulationResearchConfig,
    market_data_config: MarketDataConfig,
    portfolio: PortfolioConfig,
) -> dict[str, str]:
    contents: dict[str, str] = {}
    all_curves: list[CurvePoint] = []
    directions: dict[str, dict[str, object]] = {
        Direction.LONG.value: {},
        Direction.SHORT.value: {},
    }
    combined: dict[str, object] = {}

    for direction in (Direction.LONG, Direction.SHORT):
        for multiplier in simulation_config.trailing_atr_multipliers:
            variant = result.variant(direction, multiplier)
            name = (
                f"trades_{direction.value.lower()}_"
                f"{multiplier_slug(multiplier)}.csv"
            )
            contents[name] = _csv_text(
                TRADE_FIELDS, (trade_row(trade) for trade in variant.trades)
            )
            curve = build_curve(
                direction.value,
                multiplier,
                variant.trades,
                result.partitions,
                portfolio.capital_usdt,
            )
            all_curves.extend(curve)
            directions[direction.value][multiplier_key(multiplier)] = _metrics(
                variant.trades, curve
            )

    for multiplier in simulation_config.trailing_atr_multipliers:
        trades = (
            *result.variant(Direction.LONG, multiplier).trades,
            *result.variant(Direction.SHORT, multiplier).trades,
        )
        curve = build_curve(
            "COMBINED",
            multiplier,
            trades,
            result.partitions,
            portfolio.capital_usdt,
        )
        all_curves.extend(curve)
        combined[multiplier_key(multiplier)] = _metrics(trades, curve)

    all_curves.sort(
        key=lambda point: (
            point.view,
            point.multiplier,
            point.point_index,
        )
    )
    comparison = {
        "combined": combined,
        "directions": directions,
        "notes": {
            "funding_included": False,
            "oos_status": "OOS SEALED — NOT RUN",
            "overlapping_events_suppressed": False,
            "portfolio_equity": False,
            "selection_automatic": False,
        },
        "partition": "IN_SAMPLE",
        "schema_version": SCHEMA_VERSION,
    }
    manifest = build_manifest(
        result,
        breakout_config,
        simulation_config,
        market_data_config,
        portfolio,
    )
    contents["curves.csv"] = _csv_text(
        CURVE_FIELDS, (_curve_row(point) for point in all_curves)
    )
    contents["comparison.json"] = (
        json.dumps(comparison, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    contents["manifest.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    return contents


def write_reports(
    output_dir: Path,
    result: BreakoutSimulationResult,
    breakout_config: BreakoutResearchConfig,
    simulation_config: SimulationResearchConfig,
    market_data_config: MarketDataConfig,
    portfolio: PortfolioConfig,
) -> SimulationArtifactPaths:
    """Stage every Phase A report before atomically replacing prior files."""

    names = report_names(simulation_config)
    contents = render_reports(
        result,
        breakout_config,
        simulation_config,
        market_data_config,
        portfolio,
    )
    output_dir = Path(output_dir)
    if output_dir.exists() and not output_dir.is_dir():
        raise ResearchError(f"output path is not a directory: {output_dir}")
    parent = output_dir.parent
    staging: Path | None = None
    backup: Path | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".stage2-is-report-", dir=parent))
        backup = Path(tempfile.mkdtemp(prefix=".stage2-is-backup-", dir=parent))
        for name in names:
            (staging / name).write_text(
                contents[name], encoding="utf-8", newline=""
            )
    except OSError as exc:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        raise ResearchError(f"report staging directory could not be created: {exc}") from exc

    installed: list[str] = []
    moved_old: list[str] = []
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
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
    return SimulationArtifactPaths(output_dir=output_dir, names=names)
