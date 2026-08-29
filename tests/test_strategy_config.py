from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from trading_strategy.config import ConfigurationError
from trading_strategy.strategy_config import load_strategy_config

EXPECTED_UNIVERSE = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "LTCUSDT",
    "BCHUSDT",
    "DOTUSDT",
)

VALID_CONFIG = """\
[portfolio]
capital_usdt = "3375"
risk_per_trade = "0.0075"
max_open_futures_risk = "0.0225"
max_cluster_risk = "0.015"
max_positions = 3

[market_data]
exchange = "bybit"
category = "linear"
timeframe = "4H"
history_years = 3
universe = ["BTCUSDT", "ETHUSDT"]

[research.breakout]
breakout_lookback_bars = 20
ema_fast_period = 50
ema_slow_period = 200
atr_period = 14
swing_left_bars = 2
swing_right_bars = 2
swing_search_bars = 40
atr_buffer = "0.25"
min_stop_atr = "1.5"
max_stop_atr = "3"
max_overextension_atr = "2.5"
expected_reward_lookback_bars = 540
min_expected_reward_r = "1"
event_horizon_bars = 84
horizon_bars = [6, 18, 42, 84]
oos_start_utc = "2025-12-01T00:00:00Z"

[research.simulation]
taker_fee_rate = "0.00055"
slippage_rate = "0.0005"
trailing_activation_r = "1.5"
trailing_atr_multipliers = ["2", "2.5", "3"]
position_review_bars = 84
"""


def _write_config(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "strategy.toml"
    path.write_text(content, encoding="utf-8")
    return path


def test_repository_strategy_config_preserves_exact_risk_values() -> None:
    config = load_strategy_config()

    assert config.portfolio.capital_usdt == Decimal("3375")
    assert config.portfolio.risk_per_trade == Decimal("0.0075")
    assert config.portfolio.max_open_futures_risk == Decimal("0.0225")
    assert config.portfolio.max_cluster_risk == Decimal("0.015")
    assert config.portfolio.max_positions == 3
    assert config.market_data.exchange == "bybit"
    assert config.market_data.category == "linear"
    assert config.market_data.timeframe == "4H"
    assert config.market_data.history_years == 3
    assert config.market_data.universe == EXPECTED_UNIVERSE
    breakout = config.research.breakout
    assert breakout.breakout_lookback_bars == 20
    assert breakout.ema_fast_period == 50
    assert breakout.ema_slow_period == 200
    assert breakout.atr_period == 14
    assert breakout.swing_left_bars == 2
    assert breakout.swing_right_bars == 2
    assert breakout.swing_search_bars == 40
    assert breakout.atr_buffer == Decimal("0.25")
    assert breakout.min_stop_atr == Decimal("1.5")
    assert breakout.max_stop_atr == Decimal("3")
    assert breakout.max_overextension_atr == Decimal("2.5")
    assert breakout.expected_reward_lookback_bars == 540
    assert breakout.min_expected_reward_r == Decimal("1")
    assert breakout.event_horizon_bars == 84
    assert breakout.horizon_bars == (6, 18, 42, 84)
    assert breakout.oos_start_utc == datetime(2025, 12, 1, tzinfo=UTC)
    simulation = config.research.simulation
    assert simulation.taker_fee_rate == Decimal("0.00055")
    assert simulation.slippage_rate == Decimal("0.0005")
    assert simulation.trailing_activation_r == Decimal("1.5")
    assert simulation.trailing_atr_multipliers == (
        Decimal("2"),
        Decimal("2.5"),
        Decimal("3"),
    )
    assert simulation.position_review_bars == 84


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("[portfolio]", "[missing_portfolio]", "portfolio must be a TOML table"),
        ('capital_usdt = "3375"', "capital_usdt = 3375.0", "quoted decimal"),
        ('risk_per_trade = "0.0075"', "", "portfolio.risk_per_trade"),
        ('risk_per_trade = "0.0075"', 'risk_per_trade = "0"', "positive finite"),
        ("max_positions = 3", "max_positions = 2", "must equal 3"),
        ('exchange = "bybit"', 'exchange = "other"', "must equal 'bybit'"),
        ('category = "linear"', 'category = "inverse"', "must equal 'linear'"),
        ('timeframe = "4H"', 'timeframe = "1H"', "must equal '4H'"),
        ("history_years = 3", "history_years = 0", "must be positive"),
        (
            'universe = ["BTCUSDT", "ETHUSDT"]',
            'universe = ["BTCUSDT", "BTCUSDT"]',
            "must not contain duplicates",
        ),
        (
            'universe = ["BTCUSDT", "ETHUSDT"]',
            'universe = ["btcusdt"]',
            "must be uppercase and end with USDT",
        ),
        (
            'universe = ["BTCUSDT", "ETHUSDT"]',
            "universe = []",
            "must be a non-empty array",
        ),
    ],
)
def test_strategy_config_rejects_invalid_fields(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    path = _write_config(tmp_path, VALID_CONFIG.replace(old, new))

    with pytest.raises(ConfigurationError, match=message):
        load_strategy_config(path)


def test_strategy_config_reports_missing_file(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.toml"

    with pytest.raises(ConfigurationError, match="could not be loaded"):
        load_strategy_config(missing_path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            "breakout_lookback_bars = 20",
            "breakout_lookback_bars = 0",
            "breakout_lookback_bars must be positive",
        ),
        (
            "ema_fast_period = 50",
            "ema_fast_period = 200",
            "ema_fast_period must be less",
        ),
        (
            'atr_buffer = "0.25"',
            "atr_buffer = 0.25",
            "quoted decimal",
        ),
        (
            'min_stop_atr = "1.5"',
            'min_stop_atr = "3"',
            "min_stop_atr must be less",
        ),
        (
            "horizon_bars = [6, 18, 42, 84]",
            "horizon_bars = [6, 18, 18, 84]",
            "strictly increasing",
        ),
        (
            "horizon_bars = [6, 18, 42, 84]",
            "horizon_bars = [6, 18, 42]",
            "maximum horizon must equal",
        ),
        (
            'oos_start_utc = "2025-12-01T00:00:00Z"',
            'oos_start_utc = "2025-12-01T00:00:00"',
            "timezone-aware UTC",
        ),
        (
            'oos_start_utc = "2025-12-01T00:00:00Z"',
            'oos_start_utc = "2025-12-01T01:00:00Z"',
            "UTC 4H grid",
        ),
        (
            "atr_period = 14",
            "atr_period = true",
            "must be an integer",
        ),
        (
            'atr_buffer = "0.25"',
            'atr_buffer = "NaN"',
            "positive finite",
        ),
        (
            "swing_search_bars = 40",
            "swing_search_bars = 40\nunknown = 1",
            "contains unknown field",
        ),
    ],
)
def test_breakout_config_rejects_invalid_fields(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    path = _write_config(tmp_path, VALID_CONFIG.replace(old, new))

    with pytest.raises(ConfigurationError, match=message):
        load_strategy_config(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'taker_fee_rate = "0.00055"',
            "taker_fee_rate = 0.00055",
            "quoted decimal",
        ),
        (
            'taker_fee_rate = "0.00055"',
            'taker_fee_rate = "-0.1"',
            "nonnegative finite",
        ),
        (
            'slippage_rate = "0.0005"',
            'slippage_rate = "NaN"',
            "nonnegative finite",
        ),
        (
            'slippage_rate = "0.0005"',
            'slippage_rate = "1"',
            "must be less than 1",
        ),
        (
            'trailing_activation_r = "1.5"',
            'trailing_activation_r = "0"',
            "positive finite",
        ),
        (
            'trailing_atr_multipliers = ["2", "2.5", "3"]',
            'trailing_atr_multipliers = ["2", "2", "3"]',
            "must be unique",
        ),
        (
            'trailing_atr_multipliers = ["2", "2.5", "3"]',
            'trailing_atr_multipliers = ["2", "3", "2.5"]',
            "strictly increasing",
        ),
        (
            'trailing_atr_multipliers = ["2", "2.5", "3"]',
            'trailing_atr_multipliers = ["2", 2.5, "3"]',
            "quoted decimal",
        ),
        (
            "position_review_bars = 84",
            "position_review_bars = 83",
            "must equal 84",
        ),
        (
            "position_review_bars = 84",
            "position_review_bars = 84\nunknown = 1",
            "contains unknown field",
        ),
    ],
)
def test_simulation_config_rejects_invalid_fields(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    path = _write_config(tmp_path, VALID_CONFIG.replace(old, new))

    with pytest.raises(ConfigurationError, match=message):
        load_strategy_config(path)
