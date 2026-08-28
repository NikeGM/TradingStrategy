"""Runtime settings for public market-data transports."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from trading_strategy.exceptions import ConfigurationError


@dataclass(frozen=True, slots=True)
class BybitSettings:
    """Validated runtime settings for the public Bybit HTTP API."""

    base_url: str
    timeout_seconds: float
    max_retries: int

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> BybitSettings:
        source = os.environ if environ is None else environ
        base_url = source.get("BYBIT_BASE_URL", "https://api.bybit.com").strip()
        timeout_raw = source.get("BYBIT_TIMEOUT_SECONDS", "10").strip()
        retries_raw = source.get("BYBIT_MAX_RETRIES", "3").strip()

        try:
            parsed_url = urlsplit(base_url)
            _validated_port = parsed_url.port
        except ValueError as exc:
            raise ConfigurationError("BYBIT_BASE_URL is not a valid HTTP(S) origin") from exc
        if (
            parsed_url.scheme not in {"http", "https"}
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
            or parsed_url.path not in {"", "/"}
        ):
            raise ConfigurationError(
                "BYBIT_BASE_URL must be an HTTP(S) origin without credentials, "
                "path, query, or fragment"
            )

        try:
            timeout_seconds = float(timeout_raw)
        except ValueError as exc:
            raise ConfigurationError("BYBIT_TIMEOUT_SECONDS must be a positive number") from exc
        if timeout_seconds <= 0 or not math.isfinite(timeout_seconds):
            raise ConfigurationError("BYBIT_TIMEOUT_SECONDS must be a positive finite number")

        try:
            max_retries = int(retries_raw)
        except ValueError as exc:
            raise ConfigurationError("BYBIT_MAX_RETRIES must be an integer from 0 to 10") from exc
        if str(max_retries) != retries_raw or not 0 <= max_retries <= 10:
            raise ConfigurationError("BYBIT_MAX_RETRIES must be an integer from 0 to 10")

        return cls(
            base_url=base_url.rstrip("/"),
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )


def load_bybit_settings() -> BybitSettings:
    """Load public Bybit HTTP settings from the process environment."""

    return BybitSettings.from_env()
