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
