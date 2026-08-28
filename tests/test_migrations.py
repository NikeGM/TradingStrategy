from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import BigInteger, DateTime, Numeric, create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _psycopg_url(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture
def clean_test_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    configured_url = os.environ.get("DATABASE_URL")
    if not configured_url:
        pytest.skip("DATABASE_URL is not set; PostgreSQL migration test was not run")

    source_url = make_url(configured_url)
    if source_url.drivername != "postgresql+psycopg" or not source_url.database:
        pytest.fail("DATABASE_URL must target PostgreSQL through postgresql+psycopg")

    test_database_name = f"{source_url.database}_test"
    admin_url = source_url.set(drivername="postgresql", database="postgres")
    test_url = source_url.set(database=test_database_name)

    with psycopg.connect(_psycopg_url(admin_url), autocommit=True) as connection:
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(test_database_name)
            )
        )
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_database_name))
        )

    monkeypatch.setenv(
        "DATABASE_URL", test_url.render_as_string(hide_password=False)
    )

    try:
        yield test_url.render_as_string(hide_password=False)
    finally:
        with psycopg.connect(_psycopg_url(admin_url), autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(test_database_name)
                )
            )


@pytest.mark.integration
def test_upgrade_downgrade_and_repeated_upgrade(clean_test_database: str) -> None:
    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))

    command.upgrade(alembic_config, "head")

    engine = create_engine(clean_test_database)
    try:
        inspector = inspect(engine)
        assert {"alembic_version", "instruments", "candles"} <= set(
            inspector.get_table_names()
        )
        assert inspector.get_pk_constraint("candles")["constrained_columns"] == [
            "instrument_id",
            "timeframe",
            "open_time",
        ]
        foreign_keys = inspector.get_foreign_keys("candles")
        assert len(foreign_keys) == 1
        assert foreign_keys[0]["name"] == "fk_candles_instrument_id_instruments"
        assert foreign_keys[0]["options"]["ondelete"] == "RESTRICT"

        instrument_unique_constraints = {
            constraint["name"]: tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints("instruments")
        }
        assert instrument_unique_constraints == {
            "uq_instruments_exchange_category_symbol": (
                "exchange",
                "category",
                "symbol",
            )
        }

        candle_checks = {
            constraint["name"] for constraint in inspector.get_check_constraints("candles")
        }
        assert candle_checks == {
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

        columns = {column["name"]: column for column in inspector.get_columns("candles")}
        assert isinstance(columns["instrument_id"]["type"], BigInteger)
        assert isinstance(columns["open_time"]["type"], DateTime)
        assert columns["open_time"]["type"].timezone is True
        for column_name in ("open", "high", "low", "close", "volume", "turnover"):
            column_type = columns[column_name]["type"]
            assert isinstance(column_type, Numeric)
            assert column_type.precision == 38
            assert column_type.scale == 18
        assert inspector.get_indexes("candles") == []
    finally:
        engine.dispose()

    command.downgrade(alembic_config, "base")

    engine = create_engine(clean_test_database)
    try:
        assert {"instruments", "candles"}.isdisjoint(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    command.upgrade(alembic_config, "head")

    engine = create_engine(clean_test_database)
    try:
        assert {"instruments", "candles"} <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            stored_revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            assert stored_revision == "20260829_0001"
    finally:
        engine.dispose()
