from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from trading_strategy.market_data.bybit import (
    INSTRUMENTS_ENDPOINT,
    KLINE_ENDPOINT,
    BybitAPIError,
    BybitHTTPError,
    BybitPayloadError,
    BybitPublicClient,
    BybitTransportError,
)
from trading_strategy.market_data.settings import BybitSettings

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(max_retries: int = 0) -> BybitSettings:
    return BybitSettings(
        base_url="https://api.bybit.test",
        timeout_seconds=1,
        max_retries=max_retries,
    )


def _milliseconds(value: datetime) -> int:
    return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def _instrument_payload(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "symbol": "BTCUSDT",
        "contractType": "LinearPerpetual",
        "status": "Trading",
        "baseCoin": "BTC",
        "quoteCoin": "USDT",
        "launchTime": "1588118400000",
    }
    row.update(overrides)
    return {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"category": "linear", "list": [row]},
        "time": 1770000000000,
    }


def _kline_row(
    open_time: datetime,
    *,
    open_price: str = "100.10",
    high: str = "110.20",
    low: str = "90.30",
    close: str = "105.40",
    volume: str = "12.500",
    turnover: str = "1250.250",
) -> list[str]:
    return [
        str(_milliseconds(open_time)),
        open_price,
        high,
        low,
        close,
        volume,
        turnover,
    ]


def _kline_payload(
    rows: list[object], *, observed_at: datetime | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"category": "linear", "symbol": "BTCUSDT", "list": rows},
    }
    if observed_at is not None:
        payload["time"] = _milliseconds(observed_at)
    return payload


def _client(handler: Handler, *, max_retries: int = 0, **kwargs: object) -> BybitPublicClient:
    return BybitPublicClient(
        _settings(max_retries),
        transport=httpx.MockTransport(handler),
        **kwargs,  # type: ignore[arg-type]
    )


def test_instruments_info_uses_exact_query_and_normalizes_utc() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == INSTRUMENTS_ENDPOINT
        assert dict(request.url.params) == {"category": "linear", "symbol": "BTCUSDT"}
        assert "api_key" not in request.headers
        return httpx.Response(200, json=_instrument_payload())

    with _client(handler) as client:
        instrument = client.get_instrument_info("BTCUSDT")

    assert instrument.symbol == "BTCUSDT"
    assert instrument.category == "linear"
    assert instrument.contract_type == "LinearPerpetual"
    assert instrument.status == "Trading"
    assert instrument.base_asset == "BTC"
    assert instrument.quote_asset == "USDT"
    assert instrument.launch_time == datetime(2020, 4, 29, tzinfo=UTC)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("contractType", "LinearFutures", "contractType"),
        ("status", "PreLaunch", "status"),
        ("quoteCoin", "USDC", "quoteCoin"),
        ("baseCoin", "", "baseCoin"),
        ("launchTime", "invalid", "launchTime"),
    ],
)
def test_instruments_info_rejects_unsupported_or_malformed_instrument(
    field: str, value: object, message: str
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_instrument_payload(**{field: value}))

    with _client(handler) as client, pytest.raises(BybitPayloadError, match=message):
        client.get_instrument_info("BTCUSDT")


def test_instruments_info_requires_exactly_one_matching_symbol() -> None:
    payload = _instrument_payload(symbol="ETHUSDT")

    with _client(lambda _request: httpx.Response(200, json=payload)) as client:
        with pytest.raises(BybitPayloadError, match="found 0"):
            client.get_instrument_info("BTCUSDT")


def test_kline_query_normalizes_decimals_sorts_and_excludes_open_candle() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=16)
    observed_at = start + timedelta(hours=12)
    rows = [
        _kline_row(start + timedelta(hours=12)),
        _kline_row(start + timedelta(hours=8)),
        _kline_row(start + timedelta(hours=4)),
        _kline_row(start),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == KLINE_ENDPOINT
        assert dict(request.url.params) == {
            "category": "linear",
            "symbol": "BTCUSDT",
            "interval": "240",
            "start": str(_milliseconds(start)),
            "end": str(_milliseconds(end)),
            "limit": "1000",
        }
        return httpx.Response(200, json=_kline_payload(rows, observed_at=observed_at))

    with _client(handler) as client:
        candles = client.get_candles("BTCUSDT", start, end)

    assert [candle.open_time for candle in candles] == [
        start,
        start + timedelta(hours=4),
        start + timedelta(hours=8),
    ]
    assert candles[0].open_time.tzinfo is UTC
    assert candles[0].open == Decimal("100.10")
    assert candles[0].high == Decimal("110.20")
    assert candles[0].low == Decimal("90.30")
    assert candles[0].close == Decimal("105.40")
    assert candles[0].volume == Decimal("12.500")
    assert candles[0].turnover == Decimal("1250.250")


def test_kline_uses_clock_when_response_time_is_absent() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    payload = _kline_payload([_kline_row(start)])

    with _client(
        lambda _request: httpx.Response(200, json=payload),
        clock=lambda: start + timedelta(hours=4),
    ) as client:
        candles = client.get_candles("BTCUSDT", start, start + timedelta(hours=4))

    assert [candle.open_time for candle in candles] == [start]


def test_reverse_pagination_moves_end_back_and_deduplicates_boundary() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=16)
    observed_at = end + timedelta(hours=4)
    requested_ends: list[int] = []
    pages = [
        [_kline_row(start + timedelta(hours=12)), _kline_row(start + timedelta(hours=8))],
        [_kline_row(start + timedelta(hours=8)), _kline_row(start + timedelta(hours=4))],
        [],
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requested_ends.append(int(request.url.params["end"]))
        return httpx.Response(
            200,
            json=_kline_payload(pages[len(requested_ends) - 1], observed_at=observed_at),
        )

    with _client(handler) as client:
        candles = client.get_candles("BTCUSDT", start, end)

    eight_hours_ms = _milliseconds(start + timedelta(hours=8))
    four_hours_ms = _milliseconds(start + timedelta(hours=4))
    assert requested_ends == [_milliseconds(end), eight_hours_ms - 1, four_hours_ms - 1]
    assert [candle.open_time for candle in candles] == [
        start + timedelta(hours=4),
        start + timedelta(hours=8),
        start + timedelta(hours=12),
    ]


def test_reverse_pagination_stops_when_start_is_reached() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=12)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json=_kline_payload(
                [_kline_row(start + timedelta(hours=4)), _kline_row(start)],
                observed_at=end,
            ),
        )

    with _client(handler) as client:
        candles = client.get_candles("BTCUSDT", start, end)

    assert calls == 1
    assert [candle.open_time for candle in candles] == [start, start + timedelta(hours=4)]


def test_reverse_pagination_rejects_nonmoving_boundary() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=8)
    future_row = _kline_row(end + timedelta(milliseconds=1))

    with _client(
        lambda _request: httpx.Response(
            200, json=_kline_payload([future_row], observed_at=end + timedelta(days=1))
        )
    ) as client:
        with pytest.raises(BybitPayloadError, match="boundary did not move"):
            client.get_candles("BTCUSDT", start, end)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (["not", "an", "object"], "JSON must be an object"),
        ({"retCode": 0}, "result must be an object"),
        (
            {
                "retCode": 0,
                "result": {"category": "linear", "symbol": "BTCUSDT", "list": {}},
            },
            "result.list must be an array",
        ),
        (
            _kline_payload([["not-a-timestamp"]]),
            "malformed row 0",
        ),
        (
            _kline_payload(
                [["1767225600000", "NaN", "110", "90", "100", "1", "100"]]
            ),
            "finite",
        ),
    ],
)
def test_malformed_kline_payload_is_not_retried(
    payload: object, message: str
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=payload)

    with _client(handler, max_retries=2) as client:
        with pytest.raises(BybitPayloadError, match=message):
            client.get_candles("BTCUSDT", start, start + timedelta(hours=4))
    assert calls == 1


def test_invalid_json_is_a_non_retriable_payload_error() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=b"not-json")

    with _client(handler, max_retries=2) as client:
        with pytest.raises(BybitPayloadError, match="not valid JSON"):
            client.get_instrument_info("BTCUSDT")
    assert calls == 1


def test_bybit_api_error_is_not_retried_and_has_safe_context() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"retCode": 10001, "retMsg": "bad request"})

    with _client(handler, max_retries=2) as client:
        with pytest.raises(BybitAPIError, match=r"instruments-info.*BTCUSDT.*10001"):
            client.get_instrument_info("BTCUSDT")
    assert calls == 1


def test_transport_error_retries_then_succeeds_without_real_sleep() -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ConnectError("temporary", request=request)
        return httpx.Response(200, json=_instrument_payload())

    with _client(handler, max_retries=2, sleeper=sleeps.append) as client:
        instrument = client.get_instrument_info("BTCUSDT")

    assert instrument.symbol == "BTCUSDT"
    assert calls == 3
    assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize("status_code", [429, 500, 599])
def test_retriable_http_status_succeeds_on_retry(status_code: int) -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(status_code)
        return httpx.Response(200, json=_instrument_payload())

    with _client(handler, max_retries=1, sleeper=sleeps.append) as client:
        assert client.get_instrument_info("BTCUSDT").symbol == "BTCUSDT"
    assert calls == 2
    assert sleeps == [0.5]


def test_transport_retry_exhaustion_does_not_return_partial_success() -> None:
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("still unavailable", request=request)

    with _client(handler, max_retries=1, sleeper=sleeps.append) as client:
        with pytest.raises(BybitTransportError, match="after 2 attempts"):
            client.get_instrument_info("BTCUSDT")
    assert sleeps == [0.5]


def test_http_retry_exhaustion_reports_status() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    with _client(handler, max_retries=1, sleeper=lambda _delay: None) as client:
        with pytest.raises(BybitHTTPError, match="HTTP status 503 after 2 attempts"):
            client.get_instrument_info("BTCUSDT")
    assert calls == 2


@pytest.mark.parametrize("status_code", [302, 400])
def test_non_retriable_http_status_fails_immediately(status_code: int) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code)

    with _client(handler, max_retries=2) as client:
        with pytest.raises(
            BybitHTTPError, match=f"HTTP status {status_code} after 1 attempts"
        ):
            client.get_instrument_info("BTCUSDT")
    assert calls == 1


@pytest.mark.parametrize(
    ("symbol", "start", "end", "message"),
    [
        (
            "btcusdt",
            datetime(2026, 1, 1, tzinfo=UTC),
            datetime(2026, 1, 2, tzinfo=UTC),
            "uppercase",
        ),
        (
            "BTCUSDT",
            datetime(2026, 1, 1),
            datetime(2026, 1, 2, tzinfo=UTC),
            "timezone-aware UTC",
        ),
        (
            "BTCUSDT",
            datetime(2026, 1, 2, tzinfo=UTC),
            datetime(2026, 1, 1, tzinfo=UTC),
            "earlier than end",
        ),
    ],
)
def test_range_arguments_are_validated_before_request(
    symbol: str, start: datetime, end: datetime, message: str
) -> None:
    with _client(lambda _request: pytest.fail("request must not be made")) as client:
        with pytest.raises(ValueError, match=message):
            client.get_candles(symbol, start, end)


def test_context_manager_closes_owned_client_but_not_injected_client() -> None:
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, json=_instrument_payload())
    )
    owned_api = BybitPublicClient(_settings(), transport=transport)
    owned_http_client = owned_api._client
    with owned_api:
        assert not owned_http_client.is_closed
    assert owned_http_client.is_closed

    injected_http_client = httpx.Client(
        base_url="https://api.bybit.test", transport=transport
    )
    with BybitPublicClient(_settings(), client=injected_http_client):
        pass
    assert not injected_http_client.is_closed
    injected_http_client.close()
