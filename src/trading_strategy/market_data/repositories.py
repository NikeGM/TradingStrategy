"""Synchronous PostgreSQL repositories for normalized market data."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from trading_strategy.db.models import Candle, Instrument
from trading_strategy.market_data.domain import InstrumentInfo, MarketCandle

BYBIT_EXCHANGE = "bybit"
LINEAR_CATEGORY = "linear"
DEFAULT_BATCH_SIZE = 500


class RepositoryValidationError(ValueError):
    """Raised before SQL when a repository batch is internally inconsistent."""


@dataclass(frozen=True, slots=True)
class InstrumentWriteResult:
    instrument_id: int
    written: bool


@dataclass(frozen=True, slots=True)
class CandleWriteStats:
    received: int
    written: int
    unchanged: int


class InstrumentRepository:
    """Persist and query Bybit linear instrument metadata."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def find(
        self,
        symbol: str,
        *,
        exchange: str = BYBIT_EXCHANGE,
        category: str = LINEAR_CATEGORY,
    ) -> Instrument | None:
        return self._session.execute(
            select(Instrument).where(
                Instrument.exchange == exchange,
                Instrument.category == category,
                Instrument.symbol == symbol,
            )
        ).scalar_one_or_none()

    def get_id(
        self,
        symbol: str,
        *,
        exchange: str = BYBIT_EXCHANGE,
        category: str = LINEAR_CATEGORY,
    ) -> int | None:
        return self._session.execute(
            select(Instrument.id).where(
                Instrument.exchange == exchange,
                Instrument.category == category,
                Instrument.symbol == symbol,
            )
        ).scalar_one_or_none()

    def upsert(self, instrument: InstrumentInfo) -> InstrumentWriteResult:
        if instrument.category != LINEAR_CATEGORY:
            raise RepositoryValidationError("instrument category must equal linear")

        statement = insert(Instrument).values(
            exchange=BYBIT_EXCHANGE,
            category=LINEAR_CATEGORY,
            symbol=instrument.symbol,
            base_asset=instrument.base_asset,
            quote_asset=instrument.quote_asset,
            enabled=True,
        )
        excluded = statement.excluded
        statement = statement.on_conflict_do_update(
            constraint="uq_instruments_exchange_category_symbol",
            set_={
                "base_asset": excluded.base_asset,
                "quote_asset": excluded.quote_asset,
                "enabled": true(),
                "updated_at": func.now(),
            },
            where=or_(
                Instrument.base_asset.is_distinct_from(excluded.base_asset),
                Instrument.quote_asset.is_distinct_from(excluded.quote_asset),
                Instrument.enabled.is_distinct_from(true()),
            ),
        ).returning(Instrument.id)

        instrument_id = self._session.execute(statement).scalar_one_or_none()
        if instrument_id is not None:
            return InstrumentWriteResult(instrument_id=instrument_id, written=True)

        existing_id = self.get_id(instrument.symbol)
        if existing_id is None:  # pragma: no cover - protected by the unique constraint
            raise RuntimeError("instrument upsert completed without a persisted identity")
        return InstrumentWriteResult(instrument_id=existing_id, written=False)

    def get_latest_open_time(self, symbol: str, timeframe: str) -> datetime | None:
        return self._session.execute(
            select(func.max(Candle.open_time))
            .join(Instrument, Instrument.id == Candle.instrument_id)
            .where(
                Instrument.exchange == BYBIT_EXCHANGE,
                Instrument.category == LINEAR_CATEGORY,
                Instrument.symbol == symbol,
                Candle.timeframe == timeframe,
            )
        ).scalar_one()


class CandleRepository:
    """Batch-upsert normalized candles without unnecessary updates."""

    def __init__(self, session: Session, *, batch_size: int = DEFAULT_BATCH_SIZE) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self._session = session
        self._batch_size = batch_size

    def upsert_batch(
        self,
        instrument_id: int,
        symbol: str,
        timeframe: str,
        candles: Sequence[MarketCandle],
    ) -> CandleWriteStats:
        open_times: set[datetime] = set()
        for candle in candles:
            if candle.symbol != symbol:
                raise RepositoryValidationError(
                    f"candle symbol {candle.symbol} does not match batch symbol {symbol}"
                )
            if candle.timeframe != timeframe:
                raise RepositoryValidationError(
                    f"candle timeframe {candle.timeframe} does not match "
                    f"batch timeframe {timeframe}"
                )
            if candle.open_time in open_times:
                raise RepositoryValidationError(
                    f"duplicate candle open_time in batch: {candle.open_time.isoformat()}"
                )
            open_times.add(candle.open_time)

        written = 0
        for offset in range(0, len(candles), self._batch_size):
            batch = candles[offset : offset + self._batch_size]
            values = [
                {
                    "instrument_id": instrument_id,
                    "timeframe": timeframe,
                    "open_time": candle.open_time,
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                    "volume": candle.volume,
                    "turnover": candle.turnover,
                }
                for candle in batch
            ]
            statement = insert(Candle).values(values)
            excluded = statement.excluded
            statement = statement.on_conflict_do_update(
                constraint="pk_candles",
                set_={
                    "open": excluded.open,
                    "high": excluded.high,
                    "low": excluded.low,
                    "close": excluded.close,
                    "volume": excluded.volume,
                    "turnover": excluded.turnover,
                    "ingested_at": func.now(),
                },
                where=or_(
                    Candle.open.is_distinct_from(excluded.open),
                    Candle.high.is_distinct_from(excluded.high),
                    Candle.low.is_distinct_from(excluded.low),
                    Candle.close.is_distinct_from(excluded.close),
                    Candle.volume.is_distinct_from(excluded.volume),
                    Candle.turnover.is_distinct_from(excluded.turnover),
                ),
            ).returning(Candle.open_time)
            written += len(self._session.execute(statement).all())

        received = len(candles)
        return CandleWriteStats(
            received=received,
            written=written,
            unchanged=received - written,
        )


@dataclass(slots=True)
class MarketDataRepositories:
    instruments: InstrumentRepository
    candles: CandleRepository


def create_market_data_repositories(session: Session) -> MarketDataRepositories:
    return MarketDataRepositories(
        instruments=InstrumentRepository(session),
        candles=CandleRepository(session),
    )
