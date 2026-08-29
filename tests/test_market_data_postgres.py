from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from trading_strategy.config import DatabaseSettings
from trading_strategy.db.models import Candle, Instrument
from trading_strategy.db.session import create_database_engine, create_session_factory
from trading_strategy.market_data.domain import InstrumentInfo, MarketCandle
from trading_strategy.market_data.repositories import (
    CandleRepository,
    InstrumentRepository,
)
from trading_strategy.market_data.service import MarketDataSyncService
from trading_strategy.market_data.validator import MarketDataValidator
from trading_strategy.research.reports import REPORT_NAMES
from trading_strategy.research.service import BreakoutResearchService
from trading_strategy.research.simulation_reports import report_names
from trading_strategy.research.simulation_service import BreakoutSimulationService
from trading_strategy.strategy_config import MarketDataConfig, load_strategy_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXED_INGESTED_AT = datetime(2020, 1, 1, tzinfo=UTC)


def _psycopg_url(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture(scope="module")
def stage0_database_url() -> Iterator[str]:
    configured_url = os.environ.get("DATABASE_URL")
    if not configured_url:
        pytest.skip("DATABASE_URL is not set; PostgreSQL repository tests were not run")

    source_url = make_url(configured_url)
    if source_url.drivername != "postgresql+psycopg" or not source_url.database:
        pytest.fail("DATABASE_URL must target PostgreSQL through postgresql+psycopg")

    test_database_name = f"{source_url.database}_stage0_test"
    admin_url = source_url.set(drivername="postgresql", database="postgres")
    test_url = source_url.set(database=test_database_name)
    rendered_test_url = test_url.render_as_string(hide_password=False)

    with psycopg.connect(_psycopg_url(admin_url), autocommit=True) as connection:
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(test_database_name)
            )
        )
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_database_name))
        )

    previous_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = rendered_test_url
    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    command.upgrade(alembic_config, "head")

    try:
        yield rendered_test_url
    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url
        with psycopg.connect(_psycopg_url(admin_url), autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(test_database_name)
                )
            )


@pytest.fixture(scope="module")
def postgres_engine(stage0_database_url: str) -> Iterator[Engine]:
    engine = create_database_engine(DatabaseSettings(database_url=stage0_database_url))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def sessions(postgres_engine: Engine) -> Iterator[sessionmaker[Session]]:
    factory = create_session_factory(postgres_engine)
    with factory.begin() as session:
        session.execute(delete(Candle))
        session.execute(delete(Instrument))
    yield factory


def _instrument(
    symbol: str = "BTCUSDT",
    *,
    base_asset: str = "BTC",
    quote_asset: str = "USDT",
) -> InstrumentInfo:
    return InstrumentInfo(
        symbol=symbol,
        category="linear",
        contract_type="LinearPerpetual",
        status="Trading",
        base_asset=base_asset,
        quote_asset=quote_asset,
        launch_time=datetime(2020, 1, 1, tzinfo=UTC),
    )


def _candle(
    open_time: datetime,
    *,
    symbol: str = "BTCUSDT",
    close: str = "105",
) -> MarketCandle:
    return MarketCandle(
        symbol=symbol,
        timeframe="4H",
        open_time=open_time,
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal(close),
        volume=Decimal("12.5"),
        turnover=Decimal("1250.25"),
    )


def _market_config(*symbols: str) -> MarketDataConfig:
    return MarketDataConfig(
        exchange="bybit",
        category="linear",
        timeframe="4H",
        history_years=3,
        universe=tuple(symbols),
    )


@pytest.mark.integration
def test_instrument_insert_and_conditional_metadata_update(
    sessions: sessionmaker[Session],
) -> None:
    with sessions.begin() as session:
        inserted = InstrumentRepository(session).upsert(_instrument())
    assert inserted.written

    with sessions.begin() as session:
        stored = session.get(Instrument, inserted.instrument_id)
        assert stored is not None
        created_at = stored.created_at
        session.execute(
            update(Instrument)
            .where(Instrument.id == inserted.instrument_id)
            .values(updated_at=FIXED_INGESTED_AT, enabled=False)
        )

    with sessions.begin() as session:
        enabled_again = InstrumentRepository(session).upsert(_instrument())
    assert enabled_again.written

    with sessions.begin() as session:
        session.execute(
            update(Instrument)
            .where(Instrument.id == inserted.instrument_id)
            .values(updated_at=FIXED_INGESTED_AT)
        )
    with sessions.begin() as session:
        identical = InstrumentRepository(session).upsert(_instrument())
    assert not identical.written

    with sessions.begin() as session:
        changed = InstrumentRepository(session).upsert(
            _instrument(base_asset="XBT")
        )
    assert changed.written
    assert changed.instrument_id == inserted.instrument_id

    with sessions() as session:
        stored = session.get(Instrument, inserted.instrument_id)
        assert stored is not None
        assert stored.created_at == created_at
        assert stored.updated_at != FIXED_INGESTED_AT
        assert stored.base_asset == "XBT"
        assert stored.enabled
        assert InstrumentRepository(session).get_id("BTCUSDT") == inserted.instrument_id
        assert InstrumentRepository(session).find("BTCUSDT") is not None


@pytest.mark.integration
def test_candle_batch_replay_update_nullable_turnover_and_latest(
    sessions: sessionmaker[Session],
) -> None:
    first_time = datetime(2026, 1, 1, tzinfo=UTC)
    candles = [_candle(first_time), _candle(first_time + timedelta(hours=4))]

    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        first_stats = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )
    assert (first_stats.received, first_stats.written, first_stats.unchanged) == (2, 2, 0)

    with sessions.begin() as session:
        session.execute(
            update(Candle)
            .where(Candle.instrument_id == instrument_id)
            .values(ingested_at=FIXED_INGESTED_AT)
        )
    with sessions.begin() as session:
        replay = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )
    assert (replay.received, replay.written, replay.unchanged) == (2, 0, 2)

    with sessions() as session:
        ingested_times = session.execute(
            select(Candle.ingested_at).where(Candle.instrument_id == instrument_id)
        ).scalars().all()
        assert ingested_times == [FIXED_INGESTED_AT, FIXED_INGESTED_AT]

    changed_candle = _candle(first_time, close="106")
    with sessions.begin() as session:
        changed = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", [changed_candle]
        )
    assert changed.written == 1
    with sessions.begin() as session:
        changed_replay = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", [changed_candle]
        )
    assert changed_replay.written == 0

    with sessions.begin() as session:
        session.execute(
            update(Candle)
            .where(
                Candle.instrument_id == instrument_id,
                Candle.open_time == first_time,
            )
            .values(turnover=None, ingested_at=FIXED_INGESTED_AT)
        )
    with sessions.begin() as session:
        null_to_value = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", [changed_candle]
        )
    assert null_to_value.written == 1
    with sessions.begin() as session:
        null_safe_replay = CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", [changed_candle]
        )
    assert null_safe_replay.written == 0

    with sessions() as session:
        repository = InstrumentRepository(session)
        assert repository.get_latest_open_time("BTCUSDT", "4H") == candles[1].open_time
        assert session.scalar(select(func.count()).select_from(Candle)) == 2


@pytest.mark.integration
def test_symbol_transaction_rolls_back_instrument_and_candles(
    sessions: sessionmaker[Session],
) -> None:
    with pytest.raises(RuntimeError, match="force rollback"):
        with sessions.begin() as session:
            instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
            CandleRepository(session).upsert_batch(
                instrument_id,
                "BTCUSDT",
                "4H",
                [_candle(datetime(2026, 1, 1, tzinfo=UTC))],
            )
            raise RuntimeError("force rollback")

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Instrument)) == 0
        assert session.scalar(select(func.count()).select_from(Candle)) == 0


@pytest.mark.integration
def test_repeated_service_sync_uses_overlap_without_duplicates(
    sessions: sessionmaker[Session],
) -> None:
    now = datetime(2026, 1, 2, tzinfo=UTC)
    source_candles = [
        _candle(datetime(2026, 1, 1, tzinfo=UTC)),
        _candle(datetime(2026, 1, 1, 4, tzinfo=UTC)),
    ]

    class FakeClient:
        def __init__(self) -> None:
            self.ranges: list[tuple[datetime, datetime]] = []

        def get_instrument_info(self, _symbol: str) -> InstrumentInfo:
            return _instrument()

        def get_candles(
            self, _symbol: str, start: datetime, end: datetime
        ) -> list[MarketCandle]:
            self.ranges.append((start, end))
            return [
                candle for candle in source_candles if start <= candle.open_time < end
            ]

    client = FakeClient()
    service = MarketDataSyncService(
        _market_config("BTCUSDT"), client, sessions, clock=lambda: now
    )

    initial = service.sync()
    repeated = service.sync()

    assert initial.success and initial.results[0].written == 2
    assert repeated.success
    assert repeated.results[0].fetched == 1
    assert repeated.results[0].written == 0
    assert repeated.results[0].unchanged == 1
    assert client.ranges[1][0] == source_candles[-1].open_time
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 2


@pytest.mark.integration
def test_validator_accepts_valid_sequential_dataset(
    sessions: sessionmaker[Session],
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    candles = [_candle(start + timedelta(hours=4 * index)) for index in range(3)]
    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )

    report = MarketDataValidator(
        _market_config("BTCUSDT"),
        sessions,
        clock=lambda: datetime(2026, 1, 2, tzinfo=UTC),
    ).validate()

    assert report.valid
    assert report.row_count == 3
    assert report.results[0].min_open_time == start
    assert report.results[0].max_open_time == start + timedelta(hours=8)
    assert report.results[0].gap_count == 0


@pytest.mark.integration
def test_validator_detects_gap_grid_unclosed_and_wrong_timeframe(
    sessions: sessionmaker[Session],
) -> None:
    now = datetime(2026, 1, 2, tzinfo=UTC)
    candles = [
        _candle(datetime(2026, 1, 1, tzinfo=UTC)),
        _candle(datetime(2026, 1, 1, 8, tzinfo=UTC)),
        _candle(datetime(2026, 1, 1, 21, tzinfo=UTC)),
    ]
    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )
        session.add(
            Candle(
                instrument_id=instrument_id,
                timeframe="1H",
                open_time=datetime(2026, 1, 1, tzinfo=UTC),
                open=Decimal("100"),
                high=Decimal("110"),
                low=Decimal("90"),
                close=Decimal("105"),
                volume=Decimal("1"),
                turnover=None,
            )
        )

    result = MarketDataValidator(
        _market_config("BTCUSDT"), sessions, clock=lambda: now
    ).validate().results[0]

    assert not result.valid
    assert result.row_count == 3
    assert result.gap_count >= 1
    assert any("timestamp_grid" in example for example in result.error_examples)
    assert any("unclosed_candle" in example for example in result.error_examples)
    assert any("wrong_timeframe" in example for example in result.error_examples)


@pytest.mark.integration
def test_validator_detects_invalid_universe_state(
    sessions: sessionmaker[Session],
) -> None:
    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        session.execute(
            update(Instrument)
            .where(Instrument.id == instrument_id)
            .values(enabled=False, quote_asset="USDC")
        )

    result = MarketDataValidator(
        _market_config("BTCUSDT"),
        sessions,
        clock=lambda: datetime(2026, 1, 2, tzinfo=UTC),
    ).validate().results[0]

    assert not result.valid
    assert result.row_count == 0
    assert result.error_count >= 3
    assert any("instrument_disabled" in example for example in result.error_examples)
    assert any("instrument_quote" in example for example in result.error_examples)
    assert any("missing_candles" in example for example in result.error_examples)


@pytest.mark.integration
def test_breakout_research_service_is_read_only_and_deterministically_ordered(
    sessions: sessionmaker[Session], tmp_path: Path
) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    candles = [_candle(start + timedelta(hours=4 * index)) for index in range(15)]
    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )

    loaded = load_strategy_config()
    breakout = replace(
        loaded.research.breakout,
        breakout_lookback_bars=3,
        ema_fast_period=2,
        ema_slow_period=3,
        atr_period=2,
        swing_left_bars=1,
        swing_right_bars=1,
        swing_search_bars=5,
        expected_reward_lookback_bars=3,
        event_horizon_bars=2,
        horizon_bars=(1, 2),
        oos_start_utc=start + timedelta(hours=48),
    )
    config = replace(
        loaded,
        market_data=_market_config("BTCUSDT"),
        research=replace(loaded.research, breakout=breakout),
    )

    def snapshot() -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
        with sessions() as session:
            instruments = session.execute(
                select(
                    Instrument.id,
                    Instrument.exchange,
                    Instrument.category,
                    Instrument.symbol,
                    Instrument.base_asset,
                    Instrument.quote_asset,
                    Instrument.enabled,
                    Instrument.created_at,
                    Instrument.updated_at,
                ).order_by(Instrument.id)
            ).all()
            stored_candles = session.execute(
                select(
                    Candle.instrument_id,
                    Candle.timeframe,
                    Candle.open_time,
                    Candle.open,
                    Candle.high,
                    Candle.low,
                    Candle.close,
                    Candle.volume,
                    Candle.turnover,
                    Candle.ingested_at,
                ).order_by(Candle.instrument_id, Candle.timeframe, Candle.open_time)
            ).all()
        return [tuple(row) for row in instruments], [tuple(row) for row in stored_candles]

    before = snapshot()
    output_dir = tmp_path / "stage1"
    run = BreakoutResearchService(config, sessions).run(("BTCUSDT",), output_dir)
    after = snapshot()

    assert before == after
    assert run.result.symbols == ("BTCUSDT",)
    assert run.result.partitions[0].in_sample_count == 12
    assert run.result.partitions[0].out_of_sample_count == 3
    assert tuple(path.name for path in run.artifacts.files) == REPORT_NAMES
    assert all(path.is_file() for path in run.artifacts.files)


@pytest.mark.integration
def test_phase_a_simulation_service_is_read_only_on_postgresql(
    sessions: sessionmaker[Session], tmp_path: Path
) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    candles = [_candle(start + timedelta(hours=4 * index)) for index in range(15)]
    with sessions.begin() as session:
        instrument_id = InstrumentRepository(session).upsert(_instrument()).instrument_id
        CandleRepository(session).upsert_batch(
            instrument_id, "BTCUSDT", "4H", candles
        )

    loaded = load_strategy_config()
    breakout = replace(
        loaded.research.breakout,
        breakout_lookback_bars=3,
        ema_fast_period=2,
        ema_slow_period=3,
        atr_period=2,
        swing_left_bars=1,
        swing_right_bars=1,
        swing_search_bars=5,
        expected_reward_lookback_bars=3,
        event_horizon_bars=2,
        horizon_bars=(1, 2),
        oos_start_utc=start + timedelta(hours=48),
    )
    config = replace(
        loaded,
        market_data=_market_config("BTCUSDT"),
        research=replace(loaded.research, breakout=breakout),
    )

    def snapshot() -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
        with sessions() as session:
            instruments = session.execute(
                select(
                    Instrument.id,
                    Instrument.exchange,
                    Instrument.category,
                    Instrument.symbol,
                    Instrument.base_asset,
                    Instrument.quote_asset,
                    Instrument.enabled,
                    Instrument.created_at,
                    Instrument.updated_at,
                ).order_by(Instrument.id)
            ).all()
            stored_candles = session.execute(
                select(
                    Candle.instrument_id,
                    Candle.timeframe,
                    Candle.open_time,
                    Candle.open,
                    Candle.high,
                    Candle.low,
                    Candle.close,
                    Candle.volume,
                    Candle.turnover,
                    Candle.ingested_at,
                ).order_by(Candle.instrument_id, Candle.timeframe, Candle.open_time)
            ).all()
        return [tuple(row) for row in instruments], [tuple(row) for row in stored_candles]

    before = snapshot()
    output_dir = tmp_path / "stage2" / "is"
    run = BreakoutSimulationService(config, sessions).run(
        ("BTCUSDT",), output_dir
    )
    after = snapshot()

    assert before == after
    assert run.result.symbols == ("BTCUSDT",)
    assert run.result.partitions[0].in_sample_count == 12
    assert run.result.partitions[0].out_of_sample_count == 3
    assert tuple(path.name for path in run.artifacts.files) == report_names(
        loaded.research.simulation
    )
    assert all(path.is_file() for path in run.artifacts.files)
