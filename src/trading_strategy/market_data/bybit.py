"""Small synchronous client for the public Bybit V5 market-data API."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from trading_strategy.market_data.domain import (
    DomainValidationError,
    InstrumentInfo,
    MarketCandle,
)
from trading_strategy.market_data.settings import BybitSettings

INSTRUMENTS_ENDPOINT = "/v5/market/instruments-info"
KLINE_ENDPOINT = "/v5/market/kline"
BYBIT_CATEGORY = "linear"
SYSTEM_TIMEFRAME = "4H"
BYBIT_INTERVAL = "240"
KLINE_LIMIT = 1000
TIMEFRAME_DURATION = timedelta(hours=4)

Clock = Callable[[], datetime]
Sleeper = Callable[[float], None]

logger = logging.getLogger(__name__)


class BybitError(RuntimeError):
    """Base class for safe, contextual Bybit client errors."""


class BybitTransportError(BybitError):
    """Raised after a network transport failure cannot be recovered."""


class BybitHTTPError(BybitError):
    """Raised for an unsuccessful HTTP response."""


class BybitAPIError(BybitError):
    """Raised when Bybit reports a nonzero API return code."""


class BybitPayloadError(BybitError):
    """Raised when a successful response has an invalid schema or value."""


def _validate_symbol(symbol: str) -> str:
    if not isinstance(symbol, str) or not symbol:
        raise ValueError("symbol must be a non-empty string")
    if symbol != symbol.upper() or not symbol.endswith("USDT"):
        raise ValueError("symbol must be uppercase and end with USDT")
    return symbol


def _require_utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    if value.utcoffset() != timedelta(0):
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    return value.astimezone(UTC)


def _datetime_to_milliseconds(value: datetime) -> int:
    return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def _parse_milliseconds(raw_value: Any, field: str) -> int:
    if isinstance(raw_value, bool):
        raise ValueError(f"{field} must be Unix milliseconds")
    if isinstance(raw_value, int):
        value = raw_value
    elif isinstance(raw_value, str) and raw_value.isdigit():
        value = int(raw_value)
    else:
        raise ValueError(f"{field} must be Unix milliseconds")
    if value < 0:
        raise ValueError(f"{field} must be nonnegative Unix milliseconds")
    return value


def _milliseconds_to_datetime(value: int) -> datetime:
    seconds, milliseconds = divmod(value, 1000)
    try:
        return datetime.fromtimestamp(seconds, tz=UTC) + timedelta(
            milliseconds=milliseconds
        )
    except (OSError, OverflowError, ValueError) as exc:
        raise ValueError("timestamp is outside the supported datetime range") from exc


def _parse_decimal(raw_value: Any, field: str) -> Decimal:
    if not isinstance(raw_value, str):
        raise ValueError(f"{field} must be a decimal string")
    try:
        value = Decimal(raw_value)
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a valid decimal string") from exc
    if not value.is_finite():
        raise ValueError(f"{field} must be finite")
    return value


class BybitPublicClient:
    """Synchronous public market-data client with bounded retries."""

    def __init__(
        self,
        settings: BybitSettings | None = None,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Clock | None = None,
        sleeper: Sleeper = time.sleep,
    ) -> None:
        if client is not None and transport is not None:
            raise ValueError("pass either client or transport, not both")
        self._settings = settings or BybitSettings.from_env()
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self._settings.base_url,
            timeout=self._settings.timeout_seconds,
            transport=transport,
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleeper = sleeper

    def __enter__(self) -> BybitPublicClient:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the internally owned HTTP client, if any."""

        if self._owns_client and not self._client.is_closed:
            self._client.close()

    def _sleep_before_retry(self, retry_index: int) -> None:
        self._sleeper(min(0.5 * (2**retry_index), 8.0))

    def _request_json(
        self, endpoint: str, symbol: str, params: Mapping[str, str | int]
    ) -> dict[str, Any]:
        response: httpx.Response | None = None
        for attempt in range(self._settings.max_retries + 1):
            try:
                response = self._client.get(endpoint, params=params)
            except httpx.TransportError as exc:
                if attempt < self._settings.max_retries:
                    self._sleep_before_retry(attempt)
                    continue
                raise BybitTransportError(
                    f"{endpoint} symbol={symbol}: transport failed after {attempt + 1} attempts"
                ) from exc

            if 200 <= response.status_code <= 299:
                break
            retriable = response.status_code == 429 or 500 <= response.status_code <= 599
            if retriable and attempt < self._settings.max_retries:
                self._sleep_before_retry(attempt)
                continue
            raise BybitHTTPError(
                f"{endpoint} symbol={symbol}: HTTP status {response.status_code} "
                f"after {attempt + 1} attempts"
            )

        if response is None:  # pragma: no cover - loop always makes an attempt
            raise AssertionError("request loop did not run")
        try:
            payload = response.json()
        except ValueError as exc:
            raise BybitPayloadError(
                f"{endpoint} symbol={symbol}: response is not valid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise BybitPayloadError(
                f"{endpoint} symbol={symbol}: response JSON must be an object"
            )

        ret_code = payload.get("retCode")
        if isinstance(ret_code, bool) or not isinstance(ret_code, int):
            raise BybitPayloadError(
                f"{endpoint} symbol={symbol}: retCode must be an integer"
            )
        if ret_code != 0:
            raw_message = payload.get("retMsg")
            message = raw_message if isinstance(raw_message, str) else "no API message"
            safe_message = message.replace("\n", " ")[:160]
            raise BybitAPIError(
                f"{endpoint} symbol={symbol}: Bybit retCode={ret_code} ({safe_message})"
            )
        result = payload.get("result")
        if not isinstance(result, dict):
            raise BybitPayloadError(
                f"{endpoint} symbol={symbol}: result must be an object"
            )
        return payload

    def get_instrument_info(self, symbol: str) -> InstrumentInfo:
        """Fetch and normalize exactly one active USDT linear perpetual."""

        normalized_symbol = _validate_symbol(symbol)
        payload = self._request_json(
            INSTRUMENTS_ENDPOINT,
            normalized_symbol,
            {"category": BYBIT_CATEGORY, "symbol": normalized_symbol},
        )
        result = payload["result"]
        if result.get("category") != BYBIT_CATEGORY:
            raise BybitPayloadError(
                f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: "
                "result.category must equal linear"
            )
        rows = result.get("list")
        if not isinstance(rows, list):
            raise BybitPayloadError(
                f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: result.list must be an array"
            )

        matches: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or not isinstance(row.get("symbol"), str):
                raise BybitPayloadError(
                    f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: "
                    f"result.list[{index}].symbol must be a string"
                )
            if row["symbol"] == normalized_symbol:
                matches.append(row)
        if len(matches) != 1:
            raise BybitPayloadError(
                f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: "
                f"expected exactly one matching instrument, found {len(matches)}"
            )

        row = matches[0]
        expected_values = {
            "contractType": "LinearPerpetual",
            "status": "Trading",
            "quoteCoin": "USDT",
        }
        for field, expected in expected_values.items():
            if row.get(field) != expected:
                raise BybitPayloadError(
                    f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: "
                    f"{field} must equal {expected}"
                )
        base_asset = row.get("baseCoin")
        if not isinstance(base_asset, str) or not base_asset:
            raise BybitPayloadError(
                f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: baseCoin is required"
            )
        try:
            launch_ms = _parse_milliseconds(row.get("launchTime"), "launchTime")
            return InstrumentInfo(
                symbol=normalized_symbol,
                category=BYBIT_CATEGORY,
                contract_type=row["contractType"],
                status=row["status"],
                base_asset=base_asset,
                quote_asset=row["quoteCoin"],
                launch_time=_milliseconds_to_datetime(launch_ms),
            )
        except (ValueError, DomainValidationError) as exc:
            raise BybitPayloadError(
                f"{INSTRUMENTS_ENDPOINT} symbol={normalized_symbol}: malformed instrument: {exc}"
            ) from exc

    def _observed_at(self, payload: Mapping[str, Any], symbol: str) -> datetime:
        raw_time = payload.get("time")
        if raw_time is not None:
            try:
                return _milliseconds_to_datetime(
                    _parse_milliseconds(raw_time, "response.time")
                )
            except ValueError as exc:
                raise BybitPayloadError(
                    f"{KLINE_ENDPOINT} symbol={symbol}: malformed response.time: {exc}"
                ) from exc
        try:
            return _require_utc(self._clock(), "clock result")
        except ValueError as exc:
            raise BybitPayloadError(
                f"{KLINE_ENDPOINT} symbol={symbol}: no trustworthy observation time"
            ) from exc

    def _parse_kline_page(
        self, payload: Mapping[str, Any], symbol: str
    ) -> tuple[list[MarketCandle], list[int]]:
        result = payload["result"]
        if result.get("category") != BYBIT_CATEGORY:
            raise BybitPayloadError(
                f"{KLINE_ENDPOINT} symbol={symbol}: result.category must equal linear"
            )
        if result.get("symbol") != symbol:
            raise BybitPayloadError(
                f"{KLINE_ENDPOINT} symbol={symbol}: result.symbol must match request"
            )
        rows = result.get("list")
        if not isinstance(rows, list):
            raise BybitPayloadError(
                f"{KLINE_ENDPOINT} symbol={symbol}: result.list must be an array"
            )

        observed_at = self._observed_at(payload, symbol)
        candles: list[MarketCandle] = []
        start_times: list[int] = []
        for index, row in enumerate(rows):
            try:
                if not isinstance(row, list) or len(row) < 7:
                    raise ValueError("row must be an array with at least 7 values")
                start_ms = _parse_milliseconds(row[0], "startTime")
                candle = MarketCandle(
                    symbol=symbol,
                    timeframe=SYSTEM_TIMEFRAME,
                    open_time=_milliseconds_to_datetime(start_ms),
                    open=_parse_decimal(row[1], "open"),
                    high=_parse_decimal(row[2], "high"),
                    low=_parse_decimal(row[3], "low"),
                    close=_parse_decimal(row[4], "close"),
                    volume=_parse_decimal(row[5], "volume"),
                    turnover=_parse_decimal(row[6], "turnover"),
                )
            except (ValueError, DomainValidationError) as exc:
                raise BybitPayloadError(
                    f"{KLINE_ENDPOINT} symbol={symbol}: malformed row {index}: {exc}"
                ) from exc
            start_times.append(start_ms)
            if candle.open_time + TIMEFRAME_DURATION <= observed_at:
                candles.append(candle)
        return candles, start_times

    def get_candles(
        self, symbol: str, start: datetime, end: datetime
    ) -> list[MarketCandle]:
        """Fetch unique closed 4H candles in the half-open range ``[start, end)``."""

        normalized_symbol = _validate_symbol(symbol)
        normalized_start = _require_utc(start, "start")
        normalized_end = _require_utc(end, "end")
        if normalized_start >= normalized_end:
            raise ValueError("start must be earlier than end")

        start_ms = _datetime_to_milliseconds(normalized_start)
        original_end_ms = _datetime_to_milliseconds(normalized_end)
        page_end_ms = original_end_ms
        unique: dict[datetime, MarketCandle] = {}
        page_number = 0

        while True:
            page_number += 1
            payload = self._request_json(
                KLINE_ENDPOINT,
                normalized_symbol,
                {
                    "category": BYBIT_CATEGORY,
                    "symbol": normalized_symbol,
                    "interval": BYBIT_INTERVAL,
                    "start": start_ms,
                    "end": page_end_ms,
                    "limit": KLINE_LIMIT,
                },
            )
            candles, page_start_times = self._parse_kline_page(
                payload, normalized_symbol
            )
            logger.debug(
                "Bybit kline page=%s symbol=%s start_ms=%s end_ms=%s rows=%s",
                page_number,
                normalized_symbol,
                start_ms,
                page_end_ms,
                len(page_start_times),
            )
            if not page_start_times:
                break

            for candle in candles:
                if normalized_start <= candle.open_time < normalized_end:
                    unique[candle.open_time] = candle

            oldest_start_ms = min(page_start_times)
            if oldest_start_ms <= start_ms:
                break
            next_end_ms = oldest_start_ms - 1
            if next_end_ms >= page_end_ms:
                raise BybitPayloadError(
                    f"{KLINE_ENDPOINT} symbol={normalized_symbol}: pagination boundary did not move"
                )
            page_end_ms = next_end_ms

        return [unique[open_time] for open_time in sorted(unique)]
