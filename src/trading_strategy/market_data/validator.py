"""Read-only validation of persisted market data."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from trading_strategy.db.models import Candle, Instrument
from trading_strategy.exceptions import DatabaseOperationError
from trading_strategy.market_data.bybit import TIMEFRAME_DURATION
from trading_strategy.market_data.service import SessionFactory
from trading_strategy.strategy_config import MarketDataConfig

Clock = Callable[[], datetime]
MAX_ERROR_EXAMPLES = 5


@dataclass(frozen=True, slots=True)
class SymbolValidationReport:
    symbol: str
    row_count: int
    min_open_time: datetime | None
    max_open_time: datetime | None
    gap_count: int
    error_count: int
    error_examples: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return self.error_count == 0


@dataclass(frozen=True, slots=True)
class ValidationReport:
    results: tuple[SymbolValidationReport, ...]

    @property
    def valid(self) -> bool:
        return bool(self.results) and all(result.valid for result in self.results)

    @property
    def row_count(self) -> int:
        return sum(result.row_count for result in self.results)

    @property
    def gap_count(self) -> int:
        return sum(result.gap_count for result in self.results)

    @property
    def error_count(self) -> int:
        return sum(result.error_count for result in self.results)


class _Issues:
    def __init__(self) -> None:
        self.count = 0
        self.examples: list[str] = []

    def add(self, code: str, message: str) -> None:
        self.count += 1
        if len(self.examples) < MAX_ERROR_EXAMPLES:
            safe_message = message.replace("\n", " ")[:240]
            self.examples.append(f"{code}: {safe_message}")


class MarketDataValidator:
    """Validate configured instrument metadata and its stored 4H candles."""

    def __init__(
        self,
        config: MarketDataConfig,
        session_factory: SessionFactory,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._config = config
        self._session_factory = session_factory
        self._clock = clock or (lambda: datetime.now(UTC))

    def validate(self, symbols: Sequence[str] | None = None) -> ValidationReport:
        selected = tuple(self._config.universe if symbols is None else symbols)
        if not selected:
            raise ValueError("at least one symbol must be selected")
        unknown = [symbol for symbol in selected if symbol not in self._config.universe]
        if unknown:
            raise ValueError(f"symbol is not present in configured universe: {unknown[0]}")

        now = self._clock()
        if now.tzinfo is None or now.utcoffset() != timedelta(0):
            raise ValueError("clock result must be a timezone-aware UTC datetime")
        now = now.astimezone(UTC)

        try:
            with self._session_factory() as session:
                results = tuple(
                    self._validate_symbol(session, symbol, now) for symbol in selected
                )
        except SQLAlchemyError as exc:
            raise DatabaseOperationError("database validation operation failed") from exc
        return ValidationReport(results=results)

    def _validate_symbol(
        self, session: object, symbol: str, now: datetime
    ) -> SymbolValidationReport:
        issues = _Issues()
        instrument_rows = session.execute(  # type: ignore[attr-defined]
            select(Instrument).where(
                Instrument.exchange == self._config.exchange,
                Instrument.category == self._config.category,
                Instrument.symbol == symbol,
            )
        ).scalars().all()

        if len(instrument_rows) != 1:
            issues.add(
                "instrument_identity",
                f"expected one bybit/linear instrument, found {len(instrument_rows)}",
            )
        if not instrument_rows:
            return SymbolValidationReport(
                symbol=symbol,
                row_count=0,
                min_open_time=None,
                max_open_time=None,
                gap_count=0,
                error_count=issues.count,
                error_examples=tuple(issues.examples),
            )

        instrument = instrument_rows[0]
        if not instrument.enabled:
            issues.add("instrument_disabled", "instrument is not enabled")
        if instrument.exchange != "bybit" or instrument.category != "linear":
            issues.add(
                "instrument_source",
                f"expected bybit/linear, got {instrument.exchange}/{instrument.category}",
            )
        if instrument.symbol != symbol:
            issues.add(
                "instrument_symbol",
                f"stored symbol {instrument.symbol} does not match {symbol}",
            )
        if instrument.quote_asset != "USDT":
            issues.add(
                "instrument_quote", f"expected USDT, got {instrument.quote_asset}"
            )
        if f"{instrument.base_asset}{instrument.quote_asset}" != symbol:
            issues.add(
                "instrument_assets",
                "base_asset and quote_asset do not compose the configured symbol",
            )

        candles = session.execute(  # type: ignore[attr-defined]
            select(Candle)
            .where(Candle.instrument_id == instrument.id)
            .order_by(Candle.open_time.asc(), Candle.timeframe.asc())
        ).scalars().all()
        duplicate_groups = session.execute(  # type: ignore[attr-defined]
            select(func.count())
            .select_from(Candle)
            .where(Candle.instrument_id == instrument.id)
            .group_by(Candle.instrument_id, Candle.timeframe, Candle.open_time)
            .having(func.count() > 1)
        ).scalars().all()
        for duplicate_count in duplicate_groups:
            issues.add(
                "duplicate_identity",
                f"stored candle identity occurs {duplicate_count} times",
            )

        expected_candles: list[Candle] = []
        for candle in candles:
            if candle.timeframe != self._config.timeframe:
                issues.add(
                    "wrong_timeframe",
                    f"stored timeframe {candle.timeframe} at {candle.open_time.isoformat()}",
                )
                continue
            expected_candles.append(candle)

        if not expected_candles:
            issues.add("missing_candles", "no 4H candles are stored")

        open_times: list[datetime] = []
        seen: set[datetime] = set()
        for candle in expected_candles:
            open_time = self._validate_open_time(candle.open_time, now, issues)
            if open_time is not None:
                if open_time in seen:
                    issues.add(
                        "duplicate_identity",
                        f"duplicate open_time {open_time.isoformat()}",
                    )
                seen.add(open_time)
                open_times.append(open_time)
            self._validate_ohlcv(candle, issues)

        if open_times != sorted(open_times):
            issues.add("sort_order", "candles are not ordered by ascending open_time")

        gap_count = 0
        for previous, current in zip(open_times, open_times[1:], strict=False):
            difference = current - previous
            if difference != TIMEFRAME_DURATION:
                issues.add(
                    "time_sequence",
                    f"expected 4H after {previous.isoformat()}, got {current.isoformat()}",
                )
            if difference > TIMEFRAME_DURATION:
                missing = int(difference / TIMEFRAME_DURATION) - 1
                gap_count += max(1, missing)

        return SymbolValidationReport(
            symbol=symbol,
            row_count=len(expected_candles),
            min_open_time=min(open_times, default=None),
            max_open_time=max(open_times, default=None),
            gap_count=gap_count,
            error_count=issues.count,
            error_examples=tuple(issues.examples),
        )

    @staticmethod
    def _validate_open_time(
        raw_open_time: datetime, now: datetime, issues: _Issues
    ) -> datetime | None:
        if raw_open_time.tzinfo is None or raw_open_time.utcoffset() is None:
            issues.add("timestamp_timezone", "open_time is not timezone-aware")
            return None
        open_time = raw_open_time.astimezone(UTC)
        if (
            open_time.hour % 4 != 0
            or open_time.minute != 0
            or open_time.second != 0
            or open_time.microsecond != 0
        ):
            issues.add(
                "timestamp_grid",
                f"open_time is outside the UTC 4H grid: {open_time.isoformat()}",
            )
        if open_time + TIMEFRAME_DURATION > now:
            issues.add(
                "unclosed_candle",
                f"candle is not closed at validation time: {open_time.isoformat()}",
            )
        return open_time

    @staticmethod
    def _validate_ohlcv(candle: Candle, issues: _Issues) -> None:
        values = {
            "open": candle.open,
            "high": candle.high,
            "low": candle.low,
            "close": candle.close,
            "volume": candle.volume,
        }
        if any(
            not isinstance(value, Decimal) or not value.is_finite()
            for value in values.values()
        ):
            issues.add("numeric_value", "OHLCV contains a non-finite or non-decimal value")
            return
        if min(candle.open, candle.high, candle.low, candle.close) <= 0:
            issues.add("ohlc_positive", "OHLC values must be positive")
        if candle.high < max(candle.open, candle.low, candle.close):
            issues.add("ohlc_high", "high is below open, low, or close")
        if candle.low > min(candle.open, candle.high, candle.close):
            issues.add("ohlc_low", "low is above open, high, or close")
        if candle.volume < 0:
            issues.add("volume", "volume is negative")
        if candle.turnover is not None and (
            not isinstance(candle.turnover, Decimal)
            or not candle.turnover.is_finite()
            or candle.turnover < 0
        ):
            issues.add("turnover", "turnover is invalid or negative")


def format_symbol_validation(result: SymbolValidationReport) -> str:
    """Format one compact, deterministic CLI line."""

    status = "VALID" if result.valid else "INVALID"
    min_time = result.min_open_time.isoformat() if result.min_open_time else "-"
    max_time = result.max_open_time.isoformat() if result.max_open_time else "-"
    line = (
        f"{result.symbol} {status} rows={result.row_count} min={min_time} max={max_time} "
        f"gaps={result.gap_count} errors={result.error_count}"
    )
    if result.error_examples:
        line += " examples=" + " | ".join(result.error_examples)
    return line
