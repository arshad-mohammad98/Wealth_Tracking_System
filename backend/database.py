"""Database engine, session management, and startup initialization."""

from collections.abc import Generator
import os

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def get_database_url() -> str:
    """Return DATABASE_URL from environment/.env or raise if missing."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in your .env file (see .env.example)."
        )
    return url


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine with pool_pre_ping enabled."""
    parsed = make_url(database_url)
    connect_args: dict[str, object] = {}
    if parsed.get_backend_name() == "mysql" and "charset" not in parsed.query:
        connect_args["charset"] = "utf8mb4"

    return create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the given engine."""
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def _ensure_stock_columns(engine: Engine) -> None:
    """Idempotently add Phase 3 columns to existing stocks table if missing."""
    inspector = inspect(engine)
    if not inspector.has_table("stocks"):
        return

    existing_cols = {col["name"] for col in inspector.get_columns("stocks")}
    statements: list[str] = []
    if "yahoo_symbol" not in existing_cols:
        statements.append("ALTER TABLE stocks ADD COLUMN yahoo_symbol VARCHAR(40) NULL")
    if "highest_price_since_buy" not in existing_cols:
        statements.append(
            "ALTER TABLE stocks ADD COLUMN highest_price_since_buy NUMERIC(12, 2) NULL"
        )

    if statements:
        with engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))


def init_db(engine: Engine, session_factory: sessionmaker[Session]) -> None:
    """Create missing tables, apply column additions, and populate default seed data."""
    from backend import models  # noqa: F401
    from backend.seed import seed_data

    Base.metadata.create_all(bind=engine)
    _ensure_stock_columns(engine)
    with session_factory() as db:
        seed_data(db)


def get_db_from_factory(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield a database session, rolling back on error and always closing."""
    db = session_factory()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
