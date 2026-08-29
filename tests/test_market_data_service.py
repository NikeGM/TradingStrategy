from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from trading_strategy.market_data.domain import InstrumentInfo, MarketCandle
from trading_strategy.market_data.repositories import (
    CandleWriteStats,
    InstrumentWriteResult,
    MarketDataRepositories,
)
from trading_strategy.market_data.service import MarketDataSyncService
from trading_strategy.strategy_config import MarketDataConfig

NOW = datetime(2026, 8, 29, 12, tzinfo=UTC)


def _config(*symbols: str) -> MarketDataConfig:
    return MarketDataConfig(
        exchange="bybit",
        category="linear",
        timeframe="4H",
        history_years=3,
        universe=tuple(symbols),
    )


def _instrument(symbol: str, *, launch_time: datetime | None = None) -> InstrumentInfo:
    return InstrumentInfo(
        symbol=symbol,
        category="linear",
        contract_type="LinearPerpetual",
        status="Trading",
        base_asset=symbol.removesuffix("USDT"),
        quote_asset="USDT",
        launch_time=launch_time or datetime(2020, 1, 1, tzinfo=UTC),
    )


def _candle(
    symbol: str = "BTCUSDT",
    open_time: datetime = NOW - timedelta(hours=8),
) -> MarketCandle:
    return MarketCandle(
        symbol=symbol,
        timeframe="4H",
        open_time=open_time,
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal("105"),
        volume=Decimal("12"),
        turnover=Decimal("1200"),
    )


class FakeClient:
    def __init__(self, symbols: tuple[str, ...]) -> None:
        self.instruments = {symbol: _instrument(symbol) for symbol in symbols}
        self.candles: dict[str, list[Any]] = {symbol: [] for symbol in symbols}
        self.failures: dict[str, Exception] = {}
        self.info_calls: list[str] = []
        self.candle_calls: list[tuple[str, datetime, datetime]] = []

    def get_instrument_info(self, symbol: str) -> InstrumentInfo:
        self.info_calls.append(symbol)
        if symbol in self.failures:
            raise self.failures[symbol]
        return self.instruments[symbol]

    def get_candles(
        self, symbol: str, start: datetime, end: datetime
    ) -> list[MarketCandle]:
        self.candle_calls.append((symbol, start, end))
        return cast(list[MarketCandle], self.candles[symbol])


class FakeTransaction:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def __enter__(self) -> None:
        self._events.append("begin")

    def __exit__(self, exc_type: object, _exc: object, _traceback: object) -> bool:
        self._events.append("rollback" if exc_type is not None else "commit")
        return False


class FakeSession:
    def __init__(self) -> None:
        self.events: list[str] = []

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.events.append("close")

    def begin(self) -> FakeTransaction:
        return FakeTransaction(self.events)


class FakeSessionFactory:
    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    def __call__(self) -> FakeSession:
        session = FakeSession()
        self.sessions.append(session)
        return session


@dataclass
class FakeRepositoryState:
    latest: dict[str, datetime]
    fail_writes: set[str]
    saved: list[str]


class FakeInstrumentRepository:
    def __init__(self, state: FakeRepositoryState) -> None:
        self._state = state

    def get_latest_open_time(self, symbol: str, _timeframe: str) -> datetime | None:
        return self._state.latest.get(symbol)

    def upsert(self, instrument: InstrumentInfo) -> InstrumentWriteResult:
        return InstrumentWriteResult(
            instrument_id=list(sorted(self._state.latest | {instrument.symbol: NOW})).index(
                instrument.symbol
            )
            + 1,
            written=True,
        )


class FakeCandleRepository:
    def __init__(self, state: FakeRepositoryState) -> None:
        self._state = state

    def upsert_batch(
        self,
        _instrument_id: int,
        symbol: str,
        _timeframe: str,
        candles: list[MarketCandle],
    ) -> CandleWriteStats:
        if symbol in self._state.fail_writes:
            raise RuntimeError("simulated persistence failure")
        self._state.saved.append(symbol)
        return CandleWriteStats(received=len(candles), written=len(candles), unchanged=0)


def _service(
    config: MarketDataConfig,
    client: FakeClient,
    *,
    latest: dict[str, datetime] | None = None,
    fail_writes: set[str] | None = None,
) -> tuple[MarketDataSyncService, FakeSessionFactory, FakeRepositoryState]:
    sessions = FakeSessionFactory()
    state = FakeRepositoryState(
        latest=latest or {},
        fail_writes=fail_writes or set(),
        saved=[],
    )

    def repositories_factory(_session: object) -> MarketDataRepositories:
        return cast(
            MarketDataRepositories,
            SimpleNamespace(
                instruments=FakeInstrumentRepository(state),
                candles=FakeCandleRepository(state),
            ),
        )

    service = MarketDataSyncService(
        config,
        client,
        cast(Any, sessions),
        clock=lambda: NOW,
        repositories_factory=cast(Any, repositories_factory),
    )
    return service, sessions, state


def test_initial_range_is_limited_by_launch_time() -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    launch_time = NOW - timedelta(days=400)
    client.instruments["BTCUSDT"] = _instrument("BTCUSDT", launch_time=launch_time)
    service, sessions, _state = _service(config, client)

    report = service.sync()

    assert report.success
    assert client.candle_calls == [("BTCUSDT", launch_time, NOW)]
    assert sessions.sessions[0].events == ["close"]
    assert sessions.sessions[1].events == ["begin", "commit", "close"]


def test_initial_range_uses_configured_history_when_launch_is_older() -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    service, _sessions, _state = _service(config, client)

    assert service.sync().success

    assert client.candle_calls[0][1] == NOW - timedelta(days=365 * 3)


def test_incremental_range_overlaps_latest_stored_candle() -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    latest = NOW - timedelta(hours=8)
    client.candles["BTCUSDT"] = [_candle(open_time=latest)]
    service, _sessions, _state = _service(config, client, latest={"BTCUSDT": latest})

    report = service.sync()

    assert report.success
    assert client.candle_calls == [("BTCUSDT", latest, NOW)]
    assert report.results[0].fetched == 1
    assert report.results[0].written == 1


def test_symbols_are_sequential_and_one_client_failure_does_not_stop_universe() -> None:
    config = _config("BTCUSDT", "ETHUSDT", "SOLUSDT")
    client = FakeClient(config.universe)
    client.failures["ETHUSDT"] = RuntimeError("unavailable")
    service, _sessions, state = _service(config, client)

    report = service.sync()

    assert client.info_calls == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    assert [result.success for result in report.results] == [True, False, True]
    assert not report.success
    assert state.saved == ["BTCUSDT", "SOLUSDT"]
    assert "unexpected RuntimeError" in report.results[1].error


def test_write_failure_rolls_back_only_its_symbol_and_next_symbol_commits() -> None:
    config = _config("BTCUSDT", "ETHUSDT")
    client = FakeClient(config.universe)
    service, sessions, state = _service(config, client, fail_writes={"BTCUSDT"})

    report = service.sync()

    write_sessions = sessions.sessions[1::2]
    assert write_sessions[0].events == ["begin", "rollback", "close"]
    assert write_sessions[1].events == ["begin", "commit", "close"]
    assert [result.success for result in report.results] == [False, True]
    assert state.saved == ["ETHUSDT"]


@pytest.mark.parametrize(
    ("candles", "message"),
    [
        ([_candle("ETHUSDT")], "does not match requested symbol"),
        ([_candle(open_time=NOW - timedelta(hours=2))], "not closed"),
        ([_candle(open_time=NOW - timedelta(days=365 * 3, hours=4))], "outside"),
        ([_candle(), _candle()], "duplicate"),
        (
            [
                _candle(open_time=NOW - timedelta(hours=4)),
                _candle(open_time=NOW - timedelta(hours=8)),
            ],
            "strictly increasing",
        ),
    ],
)
def test_service_rejects_unsafe_candles_before_transaction(
    candles: list[MarketCandle], message: str
) -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    client.candles["BTCUSDT"] = candles
    service, sessions, state = _service(config, client)

    result = service.sync().results[0]

    assert not result.success
    assert message in result.error
    assert len(sessions.sessions) == 1
    assert state.saved == []


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"timeframe": "1H"}, "timeframe"),
        (
            {"open_time": datetime(2026, 8, 29, 2, tzinfo=timezone(timedelta(hours=1)))},
            "UTC",
        ),
    ],
)
def test_service_rechecks_normalized_fields_from_fake_client(
    override: dict[str, object], message: str
) -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    values = {
        "symbol": "BTCUSDT",
        "timeframe": "4H",
        "open_time": NOW - timedelta(hours=8),
        "open": Decimal("100"),
        "high": Decimal("110"),
        "low": Decimal("90"),
        "close": Decimal("105"),
        "volume": Decimal("12"),
        "turnover": Decimal("1200"),
    }
    values.update(override)
    client.candles["BTCUSDT"] = [SimpleNamespace(**values)]
    service, sessions, _state = _service(config, client)

    result = service.sync().results[0]

    assert not result.success
    assert message in result.error
    assert len(sessions.sessions) == 1


def test_service_rejects_instrument_metadata_mismatch() -> None:
    config = _config("BTCUSDT")
    client = FakeClient(config.universe)
    client.instruments["BTCUSDT"] = _instrument("ETHUSDT")
    service, sessions, _state = _service(config, client)

    result = service.sync().results[0]

    assert not result.success
    assert "instrument symbol" in result.error
    assert sessions.sessions == []
