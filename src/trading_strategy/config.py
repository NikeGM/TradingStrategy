"""Environment-based application configuration."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from trading_strategy.exceptions import ConfigurationError


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    """Validated database connection settings."""

    database_url: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> DatabaseSettings:
        source = os.environ if environ is None else environ
        database_url = source.get("DATABASE_URL", "").strip()

        if not database_url:
            raise ConfigurationError(
                "DATABASE_URL is required; export it before running the application or Alembic"
            )

        try:
            url = make_url(database_url)
        except ArgumentError as exc:
            raise ConfigurationError("DATABASE_URL is not a valid SQLAlchemy database URL") from exc

        if url.drivername != "postgresql+psycopg":
            raise ConfigurationError(
                "DATABASE_URL must use the postgresql+psycopg driver"
            )

        return cls(database_url=database_url)


def load_database_settings() -> DatabaseSettings:
    """Load database settings from the process environment."""

    return DatabaseSettings.from_env()
