"""Command-line interface for Market Data synchronization and validation."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        config = load_strategy_config(args.config)
        symbols = _selected_symbols(config, args.symbol)
        if args.market_command == "sync":
            report = run_market_data_sync(config, symbols)
            _print_sync_report(report)
            return 0 if report.success else 1
        report = run_market_data_validation(config, symbols)
        _print_validation_report(report)
        return 0 if report.valid else 1
    except (CommandError, ConfigurationError, DatabaseOperationError) as exc:
        logger.error("%s", str(exc).replace("\n", " ")[:300])
        return 1


if __name__ == "__main__":  # pragma: no cover - use python -m trading_strategy
    raise SystemExit(main())
