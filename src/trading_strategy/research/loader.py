"""Read-only deterministic loading of validated candles from PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from trading_strategy.db.models import Candle, Instrument
from trading_strategy.exceptions import DatabaseOperationError
from trading_strategy.market_data.bybit import TIMEFRAME_DURATION
from trading_strategy.market_data.service import SessionFactory
from trading_strategy.research.domain import (
    ResearchCandle,
    ResearchDataError,
    SymbolResearchData,
)
from trading_strategy.strategy_config import BreakoutResearchConfig, MarketDataConfig


class ResearchDataLoader:
    """Load detached candles without modifying database state."""

    def __init__(
        self,
        market_config: MarketDataConfig,
        research_config: BreakoutResearchConfig,
        session_factory: SessionFactory,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._market_config = market_config
        self._research_config = research_config
        self._session_factory = session_factory
        self._clock = clock or (lambda: datetime.now(UTC))

    def load(self, symbols: Sequence[str]) -> tuple[SymbolResearchData, ...]:
        selected = tuple(symbols)
        if not selected:
            raise ResearchDataError("at least one symbol must be selected")
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() != timedelta(0):
            raise ResearchDataError("research clock must be a timezone-aware UTC datetime")
        now = now.astimezone(UTC)

        try:
            with self._session_factory() as session:
                return tuple(self._load_symbol(session, symbol, now) for symbol in selected)
        except SQLAlchemyError as exc:
            raise DatabaseOperationError("database research load operation failed") from exc

    def _load_symbol(
        self, session: object, symbol: str, now: datetime
    ) -> SymbolResearchData:
        instruments = session.execute(  # type: ignore[attr-defined]
            select(Instrument).where(
                Instrument.exchange == self._market_config.exchange,
                Instrument.category == self._market_config.category,
                Instrument.symbol == symbol,
            )
        ).scalars().all()
        if len(instruments) != 1:
            raise ResearchDataError(
                f"{symbol}: expected exactly one configured instrument, found {len(instruments)}"
            )

        rows = session.execute(  # type: ignore[attr-defined]
            select(Candle)
            .where(Candle.instrument_id == instruments[0].id)
            .order_by(Candle.open_time.asc(), Candle.timeframe.asc())
        ).scalars().all()
        if not rows:
            raise ResearchDataError(f"{symbol}: no persisted candles")
        if any(row.timeframe != self._market_config.timeframe for row in rows):
            raise ResearchDataError(f"{symbol}: non-4H candle reached research loader")

        candles: list[ResearchCandle] = []
        for row in rows:
            if row.open_time.tzinfo is None or row.open_time.utcoffset() is None:
                raise ResearchDataError(
                    f"{symbol}: naive timestamp reached research loader"
                )
            candles.append(
                ResearchCandle(
                    symbol=symbol,
                    open_time=row.open_time.astimezone(UTC),
                    open=row.open,
                    high=row.high,
                    low=row.low,
                    close=row.close,
                    volume=row.volume,
                )
            )
        detached = tuple(candles)
        self._validate_sequence(symbol, detached, now)

        cutoff = self._research_config.oos_start_utc
        in_sample_count = sum(candle.open_time < cutoff for candle in detached)
        out_of_sample_count = len(detached) - in_sample_count
        warmup = max(
            self._research_config.breakout_lookback_bars,
            self._research_config.ema_slow_period,
            self._research_config.atr_period,
            self._research_config.expected_reward_lookback_bars,
        )
        minimum_in_sample = warmup + self._research_config.event_horizon_bars + 1
        if in_sample_count < minimum_in_sample:
            raise ResearchDataError(
                f"{symbol}: insufficient in-sample history; need at least "
                f"{minimum_in_sample} rows, found {in_sample_count}"
            )
        if out_of_sample_count == 0:
            raise ResearchDataError(
                f"{symbol}: no sealed out-of-sample rows at or after {cutoff.isoformat()}"
            )

        return SymbolResearchData(
            symbol=symbol,
            candles=detached,
            in_sample_count=in_sample_count,
        )

    @staticmethod
    def _validate_sequence(
        symbol: str, candles: Sequence[ResearchCandle], now: datetime
    ) -> None:
        previous_time: datetime | None = None
        for candle in candles:
            open_time = candle.open_time
            if (
                open_time.hour % 4 != 0
                or open_time.minute != 0
                or open_time.second != 0
                or open_time.microsecond != 0
            ):
                raise ResearchDataError(
                    f"{symbol}: candle is outside the UTC 4H grid at {open_time.isoformat()}"
                )
            if open_time + TIMEFRAME_DURATION > now:
                raise ResearchDataError(
                    f"{symbol}: unclosed candle reached research loader at {open_time.isoformat()}"
                )
            if previous_time is not None and open_time - previous_time != TIMEFRAME_DURATION:
                raise ResearchDataError(
                    f"{symbol}: candles are not a strict continuous 4H sequence at "
                    f"{open_time.isoformat()}"
                )
            previous_time = open_time
