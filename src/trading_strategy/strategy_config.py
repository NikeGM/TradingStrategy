"""Versioned strategy configuration loaded from TOML."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from trading_strategy.exceptions import ConfigurationError

DEFAULT_STRATEGY_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "strategy.toml"
)


@dataclass(frozen=True, slots=True)
class PortfolioConfig:
    """Stable capital and futures-risk limits."""

    capital_usdt: Decimal
    risk_per_trade: Decimal
    max_open_futures_risk: Decimal
    max_cluster_risk: Decimal
    max_positions: int


@dataclass(frozen=True, slots=True)
class MarketDataConfig:
    """Stable source, timeframe, history, and static universe settings."""

    exchange: str
    category: str
    timeframe: str
    history_years: int
    universe: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    """Validated versioned strategy configuration."""

    portfolio: PortfolioConfig
    market_data: MarketDataConfig


def _required_table(document: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    value = document.get(field)
    if not isinstance(value, dict):
        raise ConfigurationError(f"{field} must be a TOML table")
    return value


def _required_string(table: Mapping[str, Any], field: str) -> str:
    value = table.get(field.rsplit(".", 1)[-1])
    if not isinstance(value, str) or not value:
        raise ConfigurationError(f"{field} must be a non-empty string")
    return value


def _required_decimal(table: Mapping[str, Any], field: str) -> Decimal:
    raw_value = table.get(field.rsplit(".", 1)[-1])
    if not isinstance(raw_value, str):
        raise ConfigurationError(
            f"{field} must be a quoted decimal string to preserve exact precision"
        )
    try:
        value = Decimal(raw_value)
    except InvalidOperation as exc:
        raise ConfigurationError(f"{field} must be a valid decimal number") from exc
    if not value.is_finite() or value <= 0:
        raise ConfigurationError(f"{field} must be a positive finite decimal")
    return value


def _required_int(table: Mapping[str, Any], field: str) -> int:
    value = table.get(field.rsplit(".", 1)[-1])
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError(f"{field} must be an integer")
    return value


def load_strategy_config(
    path: str | Path = DEFAULT_STRATEGY_CONFIG_PATH,
) -> StrategyConfig:
    """Load and strictly validate the versioned strategy TOML file."""

    config_path = Path(path)
    try:
        with config_path.open("rb") as config_file:
            document = tomllib.load(config_file)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(
            f"strategy config could not be loaded from {config_path}: {exc}"
        ) from exc

    portfolio_table = _required_table(document, "portfolio")
    market_data_table = _required_table(document, "market_data")

    portfolio = PortfolioConfig(
        capital_usdt=_required_decimal(portfolio_table, "portfolio.capital_usdt"),
        risk_per_trade=_required_decimal(portfolio_table, "portfolio.risk_per_trade"),
        max_open_futures_risk=_required_decimal(
            portfolio_table, "portfolio.max_open_futures_risk"
        ),
        max_cluster_risk=_required_decimal(
            portfolio_table, "portfolio.max_cluster_risk"
        ),
        max_positions=_required_int(portfolio_table, "portfolio.max_positions"),
    )
    if portfolio.max_positions != 3:
        raise ConfigurationError("portfolio.max_positions must equal 3")

    exchange = _required_string(market_data_table, "market_data.exchange")
    category = _required_string(market_data_table, "market_data.category")
    timeframe = _required_string(market_data_table, "market_data.timeframe")
    if exchange != "bybit":
        raise ConfigurationError("market_data.exchange must equal 'bybit'")
    if category != "linear":
        raise ConfigurationError("market_data.category must equal 'linear'")
    if timeframe != "4H":
        raise ConfigurationError("market_data.timeframe must equal '4H'")

    history_years = _required_int(market_data_table, "market_data.history_years")
    if history_years <= 0:
        raise ConfigurationError("market_data.history_years must be positive")

    raw_universe = market_data_table.get("universe")
    if not isinstance(raw_universe, list) or not raw_universe:
        raise ConfigurationError("market_data.universe must be a non-empty array")
    universe: list[str] = []
    for index, symbol in enumerate(raw_universe):
        field = f"market_data.universe[{index}]"
        if not isinstance(symbol, str) or not symbol:
            raise ConfigurationError(f"{field} must be a non-empty string")
        if symbol != symbol.upper() or not symbol.endswith("USDT"):
            raise ConfigurationError(f"{field} must be uppercase and end with USDT")
        universe.append(symbol)
    if len(set(universe)) != len(universe):
        raise ConfigurationError("market_data.universe must not contain duplicates")

    return StrategyConfig(
        portfolio=portfolio,
        market_data=MarketDataConfig(
            exchange=exchange,
            category=category,
            timeframe=timeframe,
            history_years=history_years,
            universe=tuple(universe),
        ),
    )
