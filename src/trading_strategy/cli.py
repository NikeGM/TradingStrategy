"""Command-line interface for Market Data and sealed research workflows."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from trading_strategy.config import load_database_settings
from trading_strategy.db.session import create_database_engine, create_session_factory
from trading_strategy.exceptions import ConfigurationError, DatabaseOperationError
from trading_strategy.market_data.bybit import BybitPublicClient
from trading_strategy.market_data.service import MarketDataSyncService, SyncReport
from trading_strategy.market_data.settings import load_bybit_settings
from trading_strategy.market_data.validator import (
    MarketDataValidator,
    ValidationReport,
    format_symbol_validation,
)
from trading_strategy.research.domain import Direction, ResearchError
from trading_strategy.research.reports import format_decimal
from trading_strategy.research.service import BreakoutResearchService, BreakoutStudyRun
from trading_strategy.research.simulation import TradeState
from trading_strategy.research.simulation_service import (
    BreakoutSimulationRun,
    BreakoutSimulationService,
)
from trading_strategy.strategy_config import (
    DEFAULT_STRATEGY_CONFIG_PATH,
    StrategyConfig,
    load_strategy_config,
)

logger = logging.getLogger(__name__)


class CommandError(RuntimeError):
    """A safe expected CLI failure."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trading-strategy")
    root_commands = parser.add_subparsers(dest="root_command", required=True)
    market_data = root_commands.add_parser(
        "market-data", help="synchronize or validate persisted market data"
    )
    market_commands = market_data.add_subparsers(dest="market_command", required=True)

    for command, help_text in (
        ("sync", "fetch and upsert closed candles"),
        ("validate", "validate persisted candles without modifying them"),
    ):
        command_parser = market_commands.add_parser(command, help=help_text)
        command_parser.add_argument(
            "--symbol",
            help="one configured symbol; the complete universe is used by default",
        )
        command_parser.add_argument(
            "--config",
            type=Path,
            default=DEFAULT_STRATEGY_CONFIG_PATH,
            help="path to the versioned strategy TOML",
        )

    research = root_commands.add_parser(
        "research", help="run sealed read-only research"
    )
    research_commands = research.add_subparsers(
        dest="research_command", required=True
    )
    breakout = research_commands.add_parser(
        "breakout-study", help="run the fixed Stage 1 breakout event study"
    )
    breakout.add_argument(
        "--symbol",
        help="one configured symbol; the complete universe is used by default",
    )
    breakout.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_STRATEGY_CONFIG_PATH,
        help="path to the versioned strategy TOML",
    )
    breakout.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/stage1"),
        help="directory for deterministic CSV/JSON artifacts",
    )
    simulation = research_commands.add_parser(
        "simulate-breakout",
        help="simulate accepted Stage 1 events on in-sample data only",
    )
    simulation.add_argument(
        "--partition",
        choices=("in-sample",),
        required=True,
        help="Phase A permits only the sealed in-sample partition",
    )
    simulation.add_argument(
        "--symbol",
        help="one configured symbol; the complete universe is used by default",
    )
    simulation.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_STRATEGY_CONFIG_PATH,
        help="path to the versioned strategy TOML",
    )
    simulation.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/stage2/is"),
        help="directory for deterministic Phase A IS artifacts",
    )
    return parser


def _selected_symbols(config: StrategyConfig, symbol: str | None) -> tuple[str, ...]:
    if symbol is None:
        return config.market_data.universe
    if symbol not in config.market_data.universe:
        raise CommandError(f"symbol is not present in configured universe: {symbol}")
    return (symbol,)


def run_market_data_sync(
    config: StrategyConfig, symbols: Sequence[str]
) -> SyncReport:
    database_settings = load_database_settings()
    bybit_settings = load_bybit_settings()
    engine = create_database_engine(database_settings)
    try:
        session_factory = create_session_factory(engine)
        with BybitPublicClient(bybit_settings) as client:
            service = MarketDataSyncService(
                config.market_data,
                client,
                session_factory,
            )
            return service.sync(symbols)
    finally:
        engine.dispose()


def run_market_data_validation(
    config: StrategyConfig, symbols: Sequence[str]
) -> ValidationReport:
    database_settings = load_database_settings()
    engine = create_database_engine(database_settings)
    try:
        session_factory = create_session_factory(engine)
        validator = MarketDataValidator(config.market_data, session_factory)
        return validator.validate(symbols)
    finally:
        engine.dispose()


def run_breakout_research(
    config: StrategyConfig, symbols: Sequence[str], output_dir: Path
) -> BreakoutStudyRun:
    database_settings = load_database_settings()
    engine = create_database_engine(database_settings)
    try:
        session_factory = create_session_factory(engine)
        return BreakoutResearchService(config, session_factory).run(
            symbols, output_dir
        )
    finally:
        engine.dispose()


def run_breakout_simulation(
    config: StrategyConfig, symbols: Sequence[str], output_dir: Path
) -> BreakoutSimulationRun:
    database_settings = load_database_settings()
    engine = create_database_engine(database_settings)
    try:
        session_factory = create_session_factory(engine)
        return BreakoutSimulationService(config, session_factory).run(
            symbols, output_dir
        )
    finally:
        engine.dispose()


def _print_sync_report(report: SyncReport) -> None:
    for result in report.results:
        status = "OK" if result.success else "FAILED"
        start = result.start.isoformat() if result.start else "-"
        end = result.end.isoformat() if result.end else "-"
        line = (
            f"{result.symbol} {status} start={start} end={end} fetched={result.fetched} "
            f"received={result.received} written={result.written} "
            f"unchanged={result.unchanged}"
        )
        if result.error:
            line += f" error={result.error}"
        print(line)
    status = "OK" if report.success else "FAILED"
    print(
        f"TOTAL {status} symbols={len(report.results)} fetched={report.fetched} "
        f"written={report.written} unchanged={report.unchanged}"
    )


def _print_validation_report(report: ValidationReport) -> None:
    for result in report.results:
        print(format_symbol_validation(result))
    status = "VALID" if report.valid else "INVALID"
    print(
        f"TOTAL {status} symbols={len(report.results)} rows={report.row_count} "
        f"gaps={report.gap_count} errors={report.error_count}"
    )


def _print_breakout_research(run: BreakoutStudyRun, config: StrategyConfig) -> None:
    result = run.result
    is_start = min(partition.in_sample_start for partition in result.partitions)
    is_end = max(partition.in_sample_end for partition in result.partitions)
    is_rows = sum(partition.in_sample_count for partition in result.partitions)
    oos_rows = sum(partition.out_of_sample_count for partition in result.partitions)
    print(
        f"IS range={is_start.isoformat()}..{is_end.isoformat()} rows={is_rows}"
    )
    print(
        f"OOS SEALED cutoff={config.research.breakout.oos_start_utc.isoformat()} "
        f"rows={oos_rows} performance=NOT_COMPUTED"
    )
    for direction, events in (
        (Direction.LONG, result.long_events),
        (Direction.SHORT, result.short_events),
    ):
        rejected = sum(
            rejection.direction is direction for rejection in result.rejections
        )
        print(
            f"{direction.value} candidates={len(events) + rejected} "
            f"accepted={len(events)} rejected={rejected}"
        )
    print("FILES " + " ".join(str(path) for path in run.artifacts.files))


def _print_breakout_simulation(
    run: BreakoutSimulationRun, config: StrategyConfig
) -> None:
    is_start = min(partition.in_sample_start for partition in run.result.partitions)
    is_end = max(partition.in_sample_end for partition in run.result.partitions)
    is_rows = sum(partition.in_sample_count for partition in run.result.partitions)
    print(
        f"IS ONLY range={is_start.isoformat()}..{is_end.isoformat()} rows={is_rows}"
    )
    print(
        "OOS SEALED — NOT RUN "
        f"cutoff={config.research.breakout.oos_start_utc.isoformat()}"
    )
    for variant in run.result.variants:
        trades = variant.trades
        opened = sum(trade.opened for trade in trades)
        skipped = len(trades) - opened
        initial = sum(
            trade.final_state is TradeState.CLOSED_INITIAL_STOP for trade in trades
        )
        trailing = sum(
            trade.final_state is TradeState.CLOSED_TRAILING_STOP for trade in trades
        )
        boundary = sum(
            trade.final_state is TradeState.OPEN_AT_PARTITION_BOUNDARY
            for trade in trades
        )
        net_pnl = sum(
            (
                trade.net_pnl_usdt
                for trade in trades
                if trade.net_pnl_usdt is not None
            ),
            start=Decimal(0),
        )
        print(
            f"{variant.direction.value} trailing_atr="
            f"{format_decimal(variant.trailing_atr_multiplier)} "
            f"accepted={len(trades)} opened={opened} gap_skips={skipped} "
            f"initial_exits={initial} trailing_exits={trailing} "
            f"boundary_open={boundary} realized_net_usdt={format_decimal(net_pnl)}"
        )
    print("FILES " + " ".join(str(path) for path in run.artifacts.files))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        config = load_strategy_config(args.config)
        symbols = _selected_symbols(config, args.symbol)
        if args.root_command == "market-data":
            if args.market_command == "sync":
                report = run_market_data_sync(config, symbols)
                _print_sync_report(report)
                return 0 if report.success else 1
            report = run_market_data_validation(config, symbols)
            _print_validation_report(report)
            return 0 if report.valid else 1
        if args.research_command == "breakout-study":
            run = run_breakout_research(config, symbols, args.output_dir)
            _print_breakout_research(run, config)
            return 0
        simulation_run = run_breakout_simulation(config, symbols, args.output_dir)
        _print_breakout_simulation(simulation_run, config)
        return 0
    except (
        CommandError,
        ConfigurationError,
        DatabaseOperationError,
        ResearchError,
    ) as exc:
        logger.error("%s", str(exc).replace("\n", " ")[:300])
        return 1


if __name__ == "__main__":  # pragma: no cover - use python -m trading_strategy
    raise SystemExit(main())
