import pytest

from trading_strategy.config import ConfigurationError, DatabaseSettings
from trading_strategy.market_data.settings import BybitSettings


def test_database_settings_reads_valid_database_url() -> None:
    database_url = "postgresql+psycopg://test:test@localhost:5432/trading_strategy"

    settings = DatabaseSettings.from_env({"DATABASE_URL": database_url})

    assert settings.database_url == database_url


@pytest.mark.parametrize("environ", [{}, {"DATABASE_URL": "   "}])
def test_database_settings_requires_database_url(environ: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError, match="DATABASE_URL is required"):
        DatabaseSettings.from_env(environ)


def test_database_settings_requires_psycopg_driver() -> None:
    with pytest.raises(ConfigurationError, match=r"postgresql\+psycopg"):
        DatabaseSettings.from_env({"DATABASE_URL": "sqlite:///local.db"})


def test_bybit_settings_defaults_do_not_require_database_url() -> None:
    settings = BybitSettings.from_env({})

    assert settings.base_url == "https://api.bybit.com"
    assert settings.timeout_seconds == 10
    assert settings.max_retries == 3


def test_bybit_settings_read_environment_overrides() -> None:
    settings = BybitSettings.from_env(
        {
            "BYBIT_BASE_URL": "http://localhost:8080/",
            "BYBIT_TIMEOUT_SECONDS": "2.5",
            "BYBIT_MAX_RETRIES": "0",
        }
    )

    assert settings.base_url == "http://localhost:8080"
    assert settings.timeout_seconds == 2.5
    assert settings.max_retries == 0


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("BYBIT_BASE_URL", "ftp://api.bybit.com", "HTTP"),
        ("BYBIT_BASE_URL", "https://user:secret@api.bybit.com", "without credentials"),
        ("BYBIT_BASE_URL", "https://api.bybit.com/v5", "without credentials"),
        ("BYBIT_BASE_URL", "https://api.bybit.com:invalid", "valid HTTP"),
        ("BYBIT_TIMEOUT_SECONDS", "0", "positive finite"),
        ("BYBIT_TIMEOUT_SECONDS", "nan", "positive finite"),
        ("BYBIT_MAX_RETRIES", "-1", "from 0 to 10"),
        ("BYBIT_MAX_RETRIES", "11", "from 0 to 10"),
        ("BYBIT_MAX_RETRIES", "1.5", "from 0 to 10"),
    ],
)
def test_bybit_settings_reject_invalid_values(
    field: str, value: str, message: str
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        BybitSettings.from_env({field: value})
