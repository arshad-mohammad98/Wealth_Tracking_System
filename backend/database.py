"""Database engine, session management, and startup initialization."""

from collections.abc import Generator
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()

DEFAULT_DATABASE_URL = "sqlite:///./wealth_tracking.db"


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def get_database_url() -> str:
    """Return the configured database URL from environment or default."""
    return os.getenv("DATABASE_URL") or DEFAULT_DATABASE_URL


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite when applicable."""
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        # Ensure parent directory exists for file-backed SQLite URLs.
        db_name = make_url(database_url).database
        if db_name and db_name != ":memory:" and not db_name.startswith("file:"):
            Path(db_name).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url, connect_args=connect_args)

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the given engine."""
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def init_db(engine: Engine, session_factory: sessionmaker[Session]) -> None:
    """Create all tables and populate initial seed data if empty."""
    from backend import models  # noqa: F401
    from backend.seed import seed_data

    Base.metadata.create_all(bind=engine)
    with session_factory() as db:
        seed_data(db)


def get_db_from_factory(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield a database session and ensure it is closed after use."""
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
