"""Explicit SQLAlchemy engine and session construction."""

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from trading_strategy.config import DatabaseSettings


def create_database_engine(settings: DatabaseSettings) -> Engine:
    """Create an engine without opening a connection.

    The caller owns the returned engine and must dispose it when its lifecycle ends.
    """

    return create_engine(settings.database_url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create sessions whose transaction and close boundaries stay explicit."""

    return sessionmaker(bind=engine, expire_on_commit=False)
