from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trading_strategy.market_data.domain import (
    DomainValidationError,
    InstrumentInfo,
    MarketCandle,
)


def _candle(**overrides: object) -> MarketCandle:
    values = {
        "symbol": "BTCUSDT",
        "timeframe": "4H",
        "open_time": datetime(2026, 1, 1, tzinfo=UTC),
        "open": Decimal("100"),
        "high": Decimal("110"),
        "low": Decimal("90"),
        "close": Decimal("105"),
        "volume": Decimal("12.5"),
        "turnover": Decimal("1250.25"),
    }
    values.update(overrides)
    return MarketCandle(**values)  # type: ignore[arg-type]


def test_domain_values_are_frozen_slotted_dataclasses() -> None:
    candle = _candle()
    instrument = InstrumentInfo(
        symbol="BTCUSDT",
        category="linear",
        contract_type="LinearPerpetual",
        status="Trading",
        base_asset="BTC",
        quote_asset="USDT",
        launch_time=datetime(2020, 1, 1, tzinfo=UTC),
    )

    assert not hasattr(candle, "__dict__")
    assert not hasattr(instrument, "__dict__")
    with pytest.raises(FrozenInstanceError):
        candle.close = Decimal("1")  # type: ignore[misc]


@pytest.mark.parametrize(
    "open_time",
    [datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1)))],
)
def test_candle_requires_timezone_aware_utc(open_time: datetime) -> None:
    with pytest.raises(DomainValidationError, match="UTC"):
        _candle(open_time=open_time)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("open", Decimal("0"), "positive"),
        ("close", Decimal("NaN"), "finite Decimal"),
        ("volume", Decimal("-1"), "nonnegative"),
        ("turnover", Decimal("-1"), "nonnegative"),
        ("high", Decimal("99"), "high must not"),
        ("low", Decimal("106"), "low must not"),
        ("open", 100.0, "finite Decimal"),
    ],
)
def test_candle_rejects_invalid_numeric_values(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(DomainValidationError, match=message):
        _candle(**{field: value})
