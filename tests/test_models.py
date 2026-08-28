from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Numeric,
    String,
    UniqueConstraint,
)

from trading_strategy.db import Base


def test_metadata_contains_only_initial_market_data_tables() -> None:
    assert set(Base.metadata.tables) == {"instruments", "candles"}


def test_instruments_metadata() -> None:
    instruments = Base.metadata.tables["instruments"]

    assert isinstance(instruments.c.id.type, BigInteger)
    assert [column.name for column in instruments.primary_key.columns] == ["id"]
    for column_name, length in {
        "exchange": 32,
        "category": 32,
        "symbol": 64,
        "base_asset": 32,
        "quote_asset": 32,
    }.items():
        assert isinstance(instruments.c[column_name].type, String)
        assert instruments.c[column_name].type.length == length
        assert instruments.c[column_name].nullable is False
    assert isinstance(instruments.c.enabled.type, Boolean)
    assert instruments.c.enabled.nullable is False
    assert instruments.c.enabled.server_default is not None
    assert instruments.c.created_at.server_default is not None
    assert instruments.c.updated_at.server_default is not None
    assert isinstance(instruments.c.created_at.type, DateTime)
    assert instruments.c.created_at.type.timezone is True
    assert instruments.c.updated_at.type.timezone is True

    unique_constraints = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in instruments.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert unique_constraints == {
        "uq_instruments_exchange_category_symbol": ("exchange", "category", "symbol")
    }

    check_names = {
        constraint.name
        for constraint in instruments.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert check_names == {
        "ck_instruments_exchange_not_empty",
        "ck_instruments_category_not_empty",
        "ck_instruments_symbol_not_empty",
        "ck_instruments_base_asset_not_empty",
        "ck_instruments_quote_asset_not_empty",
    }


def test_candles_metadata() -> None:
    candles = Base.metadata.tables["candles"]

    assert [column.name for column in candles.primary_key.columns] == [
        "instrument_id",
        "timeframe",
        "open_time",
    ]
    assert isinstance(candles.c.instrument_id.type, BigInteger)
    assert isinstance(candles.c.timeframe.type, String)
    assert candles.c.timeframe.type.length == 16
    assert isinstance(candles.c.open_time.type, DateTime)
    assert candles.c.open_time.type.timezone is True
    assert candles.c.ingested_at.type.timezone is True
    assert candles.c.ingested_at.server_default is not None

    for column_name in ("open", "high", "low", "close", "volume", "turnover"):
        column_type = candles.c[column_name].type
        assert isinstance(column_type, Numeric)
        assert column_type.precision == 38
        assert column_type.scale == 18
        assert candles.c[column_name].nullable is (column_name == "turnover")

    foreign_keys = list(candles.foreign_key_constraints)
    assert len(foreign_keys) == 1
    assert foreign_keys[0].name == "fk_candles_instrument_id_instruments"
    assert foreign_keys[0].ondelete == "RESTRICT"
    assert foreign_keys[0].referred_table.name == "instruments"

    check_names = {
        constraint.name
        for constraint in candles.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert check_names == {
        "ck_candles_timeframe_not_empty",
        "ck_candles_prices_positive",
        "ck_candles_volume_nonnegative",
        "ck_candles_turnover_nonnegative",
        "ck_candles_high_not_below_low",
        "ck_candles_high_not_below_open",
        "ck_candles_high_not_below_close",
        "ck_candles_low_not_above_open",
        "ck_candles_low_not_above_close",
    }

    assert not candles.indexes
