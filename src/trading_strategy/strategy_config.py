"""Versioned strategy configuration loaded from TOML."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
class BreakoutResearchConfig:
    """Versioned parameters for the single Stage 1 breakout hypothesis."""

    breakout_lookback_bars: int
    ema_fast_period: int
    ema_slow_period: int
    atr_period: int
    swing_left_bars: int
    swing_right_bars: int
    swing_search_bars: int
    atr_buffer: Decimal
    min_stop_atr: Decimal
    max_stop_atr: Decimal
    max_overextension_atr: Decimal
    expected_reward_lookback_bars: int
    min_expected_reward_r: Decimal
    event_horizon_bars: int
    horizon_bars: tuple[int, ...]
    oos_start_utc: datetime


@dataclass(frozen=True, slots=True)
class SimulationResearchConfig:
    """Versioned parameters for the Stage 2 Phase A simulator."""

    taker_fee_rate: Decimal
    slippage_rate: Decimal
    trailing_activation_r: Decimal
    trailing_atr_multipliers: tuple[Decimal, ...]
    position_review_bars: int


@dataclass(frozen=True, slots=True)
class ResearchConfig:
    """Versioned research settings."""

    breakout: BreakoutResearchConfig
    simulation: SimulationResearchConfig


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    """Validated versioned strategy configuration."""

    portfolio: PortfolioConfig
    market_data: MarketDataConfig
    research: ResearchConfig


def _required_table(document: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    value = document.get(field.rsplit(".", 1)[-1])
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


def _required_nonnegative_decimal(
    table: Mapping[str, Any], field: str
) -> Decimal:
    raw_value = table.get(field.rsplit(".", 1)[-1])
    if not isinstance(raw_value, str):
        raise ConfigurationError(
            f"{field} must be a quoted decimal string to preserve exact precision"
        )
    try:
        value = Decimal(raw_value)
    except InvalidOperation as exc:
        raise ConfigurationError(f"{field} must be a valid decimal number") from exc
    if not value.is_finite() or value < 0:
        raise ConfigurationError(f"{field} must be a nonnegative finite decimal")
    return value


def _required_int(table: Mapping[str, Any], field: str) -> int:
    value = table.get(field.rsplit(".", 1)[-1])
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError(f"{field} must be an integer")
    return value


def _required_positive_int(table: Mapping[str, Any], field: str) -> int:
    value = _required_int(table, field)
    if value <= 0:
        raise ConfigurationError(f"{field} must be positive")
    return value


def _required_int_array(table: Mapping[str, Any], field: str) -> tuple[int, ...]:
    raw_value = table.get(field.rsplit(".", 1)[-1])
    if not isinstance(raw_value, list) or not raw_value:
        raise ConfigurationError(f"{field} must be a non-empty integer array")
    values: list[int] = []
    for index, value in enumerate(raw_value):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigurationError(f"{field}[{index}] must be a positive integer")
        values.append(value)
    return tuple(values)


def _required_positive_decimal_array(
    table: Mapping[str, Any], field: str
) -> tuple[Decimal, ...]:
    raw_value = table.get(field.rsplit(".", 1)[-1])
    if not isinstance(raw_value, list) or not raw_value:
        raise ConfigurationError(f"{field} must be a non-empty quoted decimal array")
    values: list[Decimal] = []
    for index, raw_item in enumerate(raw_value):
        item_field = f"{field}[{index}]"
        if not isinstance(raw_item, str):
            raise ConfigurationError(
                f"{item_field} must be a quoted decimal string to preserve exact precision"
            )
        try:
            value = Decimal(raw_item)
        except InvalidOperation as exc:
            raise ConfigurationError(
                f"{item_field} must be a valid decimal number"
            ) from exc
        if not value.is_finite() or value <= 0:
            raise ConfigurationError(
                f"{item_field} must be a positive finite decimal"
            )
        values.append(value)
    return tuple(values)


def _required_utc_datetime(table: Mapping[str, Any], field: str) -> datetime:
    raw_value = _required_string(table, field)
    try:
        value = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConfigurationError(f"{field} must be an ISO 8601 datetime") from exc
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ConfigurationError(f"{field} must be a timezone-aware UTC datetime")
    value = value.astimezone(UTC)
    if (
        value.hour % 4 != 0
        or value.minute != 0
        or value.second != 0
        or value.microsecond != 0
    ):
        raise ConfigurationError(f"{field} must lie on the UTC 4H grid")
    return value


def _reject_unknown_fields(
    table: Mapping[str, Any], allowed: set[str], field: str
) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigurationError(f"{field} contains unknown field: {unknown[0]}")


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
    research_table = _required_table(document, "research")
    breakout_table = _required_table(research_table, "research.breakout")
    simulation_table = _required_table(research_table, "research.simulation")
    _reject_unknown_fields(research_table, {"breakout", "simulation"}, "research")
    _reject_unknown_fields(
        breakout_table,
        {
            "atr_buffer",
            "atr_period",
            "breakout_lookback_bars",
            "ema_fast_period",
            "ema_slow_period",
            "event_horizon_bars",
            "expected_reward_lookback_bars",
            "horizon_bars",
            "max_overextension_atr",
            "max_stop_atr",
            "min_expected_reward_r",
            "min_stop_atr",
            "oos_start_utc",
            "swing_left_bars",
            "swing_right_bars",
            "swing_search_bars",
        },
        "research.breakout",
    )
    _reject_unknown_fields(
        simulation_table,
        {
            "position_review_bars",
            "slippage_rate",
            "taker_fee_rate",
            "trailing_activation_r",
            "trailing_atr_multipliers",
        },
        "research.simulation",
    )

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

    history_years = _required_positive_int(
        market_data_table, "market_data.history_years"
    )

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

    breakout = BreakoutResearchConfig(
        breakout_lookback_bars=_required_positive_int(
            breakout_table, "research.breakout.breakout_lookback_bars"
        ),
        ema_fast_period=_required_positive_int(
            breakout_table, "research.breakout.ema_fast_period"
        ),
        ema_slow_period=_required_positive_int(
            breakout_table, "research.breakout.ema_slow_period"
        ),
        atr_period=_required_positive_int(
            breakout_table, "research.breakout.atr_period"
        ),
        swing_left_bars=_required_positive_int(
            breakout_table, "research.breakout.swing_left_bars"
        ),
        swing_right_bars=_required_positive_int(
            breakout_table, "research.breakout.swing_right_bars"
        ),
        swing_search_bars=_required_positive_int(
            breakout_table, "research.breakout.swing_search_bars"
        ),
        atr_buffer=_required_decimal(
            breakout_table, "research.breakout.atr_buffer"
        ),
        min_stop_atr=_required_decimal(
            breakout_table, "research.breakout.min_stop_atr"
        ),
        max_stop_atr=_required_decimal(
            breakout_table, "research.breakout.max_stop_atr"
        ),
        max_overextension_atr=_required_decimal(
            breakout_table, "research.breakout.max_overextension_atr"
        ),
        expected_reward_lookback_bars=_required_positive_int(
            breakout_table, "research.breakout.expected_reward_lookback_bars"
        ),
        min_expected_reward_r=_required_decimal(
            breakout_table, "research.breakout.min_expected_reward_r"
        ),
        event_horizon_bars=_required_positive_int(
            breakout_table, "research.breakout.event_horizon_bars"
        ),
        horizon_bars=_required_int_array(
            breakout_table, "research.breakout.horizon_bars"
        ),
        oos_start_utc=_required_utc_datetime(
            breakout_table, "research.breakout.oos_start_utc"
        ),
    )
    if breakout.ema_fast_period >= breakout.ema_slow_period:
        raise ConfigurationError(
            "research.breakout.ema_fast_period must be less than ema_slow_period"
        )
    if breakout.min_stop_atr >= breakout.max_stop_atr:
        raise ConfigurationError(
            "research.breakout.min_stop_atr must be less than max_stop_atr"
        )
    if any(
        current >= following
        for current, following in zip(
            breakout.horizon_bars, breakout.horizon_bars[1:], strict=False
        )
    ):
        raise ConfigurationError(
            "research.breakout.horizon_bars must be strictly increasing"
        )
    if breakout.horizon_bars[-1] != breakout.event_horizon_bars:
        raise ConfigurationError(
            "research.breakout maximum horizon must equal event_horizon_bars"
        )

    simulation = SimulationResearchConfig(
        taker_fee_rate=_required_nonnegative_decimal(
            simulation_table, "research.simulation.taker_fee_rate"
        ),
        slippage_rate=_required_nonnegative_decimal(
            simulation_table, "research.simulation.slippage_rate"
        ),
        trailing_activation_r=_required_decimal(
            simulation_table, "research.simulation.trailing_activation_r"
        ),
        trailing_atr_multipliers=_required_positive_decimal_array(
            simulation_table, "research.simulation.trailing_atr_multipliers"
        ),
        position_review_bars=_required_positive_int(
            simulation_table, "research.simulation.position_review_bars"
        ),
    )
    if simulation.taker_fee_rate >= 1:
        raise ConfigurationError(
            "research.simulation.taker_fee_rate must be less than 1"
        )
    if simulation.slippage_rate >= 1:
        raise ConfigurationError(
            "research.simulation.slippage_rate must be less than 1"
        )
    if len(set(simulation.trailing_atr_multipliers)) != len(
        simulation.trailing_atr_multipliers
    ):
        raise ConfigurationError(
            "research.simulation.trailing_atr_multipliers must be unique"
        )
    if any(
        current >= following
        for current, following in zip(
            simulation.trailing_atr_multipliers,
            simulation.trailing_atr_multipliers[1:],
            strict=False,
        )
    ):
        raise ConfigurationError(
            "research.simulation.trailing_atr_multipliers must be strictly increasing"
        )
    if simulation.position_review_bars != 84:
        raise ConfigurationError(
            "research.simulation.position_review_bars must equal 84"
        )

    return StrategyConfig(
        portfolio=portfolio,
        market_data=MarketDataConfig(
            exchange=exchange,
            category=category,
            timeframe=timeframe,
            history_years=history_years,
            universe=tuple(universe),
        ),
        research=ResearchConfig(breakout=breakout, simulation=simulation),
    )
