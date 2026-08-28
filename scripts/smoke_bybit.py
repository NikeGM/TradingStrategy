"""Read-only mainnet smoke check for the public Bybit market-data client."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from trading_strategy.market_data.bybit import BybitPublicClient
from trading_strategy.market_data.settings import BybitSettings


def main() -> None:
    now = datetime.now(UTC)
    current_boundary = now.replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=now.hour % 4
    )
    start = current_boundary - timedelta(hours=8)

    with BybitPublicClient(BybitSettings.from_env()) as client:
        instrument = client.get_instrument_info("BTCUSDT")
        candles = client.get_candles("BTCUSDT", start, now)

    if not candles:
        raise RuntimeError("Bybit smoke request returned no closed BTCUSDT candles")
    if not all(candle.open_time.tzinfo is UTC for candle in candles):
        raise RuntimeError("Bybit smoke request did not normalize candle times to UTC")
    if not all(
        isinstance(value, Decimal)
        for candle in candles
        for value in (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume,
            candle.turnover,
        )
    ):
        raise RuntimeError("Bybit smoke request did not normalize numeric values to Decimal")
    if not all(candle.open_time + timedelta(hours=4) <= now for candle in candles):
        raise RuntimeError("Bybit smoke request returned an unclosed candle")

    print(
        f"instrument={instrument.symbol} launch_time={instrument.launch_time.isoformat()} "
        f"closed_candles={len(candles)} newest={candles[-1].open_time.isoformat()} "
        f"numeric_type={type(candles[-1].close).__name__}"
    )


if __name__ == "__main__":
    main()
