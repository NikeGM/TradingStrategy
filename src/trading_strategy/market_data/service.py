"""Application service for sequential, transaction-isolated market-data sync."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol, cast

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from trading_strategy.market_data.bybit import TIMEFRAME_DURATION, BybitError
from trading_strategy.market_data.domain import (
    DomainValidationError,
    InstrumentInfo,
    MarketCandle,
)
from trading_strategy.market_data.repositories import (
    CandleWriteStats,
    MarketDataRepositories,
    RepositoryValidationError,
    create_market_data_repositories,
)
from trading_strategy.strategy_config import MarketDataConfig

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
RepositoryFactory = Callable[[Session], MarketDataRepositories]


class MarketDataClient(Protocol):
    def get_instrument_info(self, symbol: str) -> InstrumentInfo: ...

    def get_candles(
        self, symbol: str, start: datetime, end: datetime
    ) -> list[MarketCandle]: ...


class SessionFactory(Protocol):
    def __call__(self) -> Session: ...


class SyncDataError(ValueError):
    """Raised when normalized data fails application-level safety checks."""


@dataclass(frozen=True, slots=True)
class SymbolSyncResult:
    symbol: str
    start: datetime | None
    end: datetime | None
    fetched: int
    received: int
    written: int
    unchanged: int
    success: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class SyncReport:
    results: tuple[SymbolSyncResult, ...]

    @property
    def success(self) -> bool:
        return bool(self.results) and all(result.success for result in self.results)

    @property
    def fetched(self) -> int:
        return sum(result.fetched for result in self.results)

    @property
    def written(self) -> int:
        return sum(result.written for result in self.results)

    @property
    def unchanged(self) -> int:
        return sum(result.unchanged for result in self.results)


def _require_utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise SyncDataError(f"{field} must be a timezone-aware UTC datetime")
    if value.utcoffset() != timedelta(0):
        raise SyncDataError(f"{field} must be a timezone-aware UTC datetime")
    return value.astimezone(UTC)


def _safe_symbol_error(exc: Exception) -> str:
    if isinstance(exc, SQLAlchemyError):
        return "database operation failed"
    if isinstance(
        exc,
        BybitError
        | DomainValidationError
        | RepositoryValidationError
        | SyncDataError
        | ValueError,
    ):
        return str(exc).replace("\n", " ")[:300]
    return f"unexpected {type(exc).__name__} while processing symbol"


class MarketDataSyncService:
    """Fetch and persist each configured symbol independently and sequentially."""

    def __init__(
        self,
        config: MarketDataConfig,
        client: MarketDataClient,
        session_factory: SessionFactory,
        *,
        clock: Clock | None = None,
        repositories_factory: RepositoryFactory = create_market_data_repositories,
    ) -> None:
        self._config = config
        self._client = client
        self._session_factory = session_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        self._repositories_factory = repositories_factory

    def sync(self, symbols: Sequence[str] | None = None) -> SyncReport:
        selected = tuple(self._config.universe if symbols is None else symbols)
        if not selected:
            raise ValueError("at least one symbol must be selected")
        unknown = [symbol for symbol in selected if symbol not in self._config.universe]
        if unknown:
            raise ValueError(f"symbol is not present in configured universe: {unknown[0]}")

        results: list[SymbolSyncResult] = []
        for symbol in selected:
            results.append(self._sync_symbol(symbol))
        return SyncReport(results=tuple(results))

    def _sync_symbol(self, symbol: str) -> SymbolSyncResult:
        start: datetime | None = None
        end: datetime | None = None
        fetched = 0
        logger.info("market-data sync started symbol=%s", symbol)

        try:
            instrument = self._client.get_instrument_info(symbol)
            self._validate_instrument(symbol, instrument)
            end = _require_utc(self._clock(), "clock result")

            with self._session_factory() as read_session:
                latest = self._repositories_factory(
                    cast(Session, read_session)
                ).instruments.get_latest_open_time(symbol, self._config.timeframe)

            if latest is None:
                history_start = end - timedelta(days=365 * self._config.history_years)
                launch_time = _require_utc(instrument.launch_time, "instrument launch_time")
                start = max(history_start, launch_time)
            else:
                start = _require_utc(latest, "latest stored open_time")
            if start >= end:
                raise SyncDataError("sync range start must be earlier than end")

            logger.info(
                "market-data fetch symbol=%s start=%s end=%s",
                symbol,
                start.isoformat(),
                end.isoformat(),
            )
            candles = self._client.get_candles(symbol, start, end)
            fetched = len(candles)
            self._validate_candles(symbol, start, end, candles)

            with self._session_factory() as write_session:
                with write_session.begin():
                    repositories = self._repositories_factory(
                        cast(Session, write_session)
                    )
                    instrument_result = repositories.instruments.upsert(instrument)
                    stats = repositories.candles.upsert_batch(
                        instrument_result.instrument_id,
                        symbol,
                        self._config.timeframe,
                        candles,
                    )

            logger.info(
                "market-data sync finished symbol=%s fetched=%s written=%s unchanged=%s",
                symbol,
                fetched,
                stats.written,
                stats.unchanged,
            )
            return self._success_result(symbol, start, end, fetched, stats)
        except Exception as exc:  # one symbol must not prevent the remaining universe
            error = _safe_symbol_error(exc)
            logger.error("market-data sync failed symbol=%s reason=%s", symbol, error)
            return SymbolSyncResult(
                symbol=symbol,
                start=start,
                end=end,
                fetched=fetched,
                received=0,
                written=0,
                unchanged=0,
                success=False,
                error=error,
            )

    @staticmethod
    def _validate_instrument(symbol: str, instrument: InstrumentInfo) -> None:
        expected = {
            "symbol": symbol,
            "category": "linear",
            "contract_type": "LinearPerpetual",
            "status": "Trading",
            "quote_asset": "USDT",
        }
        for field, value in expected.items():
            if getattr(instrument, field) != value:
                raise SyncDataError(
                    f"instrument {field} does not match expected value {value}"
                )
        _require_utc(instrument.launch_time, "instrument launch_time")

    def _validate_candles(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        candles: Sequence[MarketCandle],
    ) -> None:
        seen: set[datetime] = set()
        previous: datetime | None = None
        now = end

        for candle in candles:
            if candle.symbol != symbol:
                raise SyncDataError(
                    f"candle symbol {candle.symbol} does not match requested symbol {symbol}"
                )
            if candle.timeframe != self._config.timeframe:
                raise SyncDataError(
                    f"candle timeframe {candle.timeframe} does not match {self._config.timeframe}"
                )
            open_time = _require_utc(candle.open_time, "candle open_time")
            if open_time in seen:
                raise SyncDataError(
                    f"duplicate candle open_time: {open_time.isoformat()}"
                )
            if previous is not None and open_time <= previous:
                raise SyncDataError("candle timestamps must be strictly increasing")
            if open_time + TIMEFRAME_DURATION > now:
                raise SyncDataError(
                    f"candle is not closed: {open_time.isoformat()}"
                )
            if not start <= open_time < end:
                raise SyncDataError(
                    f"candle is outside requested range: {open_time.isoformat()}"
                )
            seen.add(open_time)
            previous = open_time

    @staticmethod
    def _success_result(
        symbol: str,
        start: datetime,
        end: datetime,
        fetched: int,
        stats: CandleWriteStats,
    ) -> SymbolSyncResult:
        return SymbolSyncResult(
            symbol=symbol,
            start=start,
            end=end,
            fetched=fetched,
            received=stats.received,
            written=stats.written,
            unchanged=stats.unchanged,
            success=True,
        )
