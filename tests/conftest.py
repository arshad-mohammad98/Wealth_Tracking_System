"""Pytest configuration, MySQL test database safety guards, and ASGI test client."""

import asyncio
from collections.abc import Generator
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import anyio
from anyio.from_thread import start_blocking_portal
from dotenv import load_dotenv
import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database import Base, create_db_engine, create_session_factory  # noqa: E402
from backend.main import create_app  # noqa: E402
from backend.models import (  # noqa: E402
    Account,
    AlertLog,
    BalanceAlert,
    Budget,
    BudgetAlertSent,
    Category,
    Goal,
    GoalReminderSent,
    NetWorthSnapshot,
    PriceHistory,
    RecurringOccurrence,
    RecurringTransfer,
    Setting,
    Stock,
    StockTrade,
    StopLossRule,
    Transaction,
)
from backend.seed import seed_data  # noqa: E402


def validate_test_database_url(
    test_database_url: str | None,
    real_database_url: str | None = None,
) -> str:
    """Enforce that tests only execute against a dedicated MySQL *_test database."""
    if not test_database_url or not test_database_url.strip():
        raise RuntimeError(
            "Refusing to run tests: TEST_DATABASE_URL is not set. "
            "Set TEST_DATABASE_URL in .env (database name must end with '_test')."
        )

    cleaned_test_url = test_database_url.strip()
    parsed_test = make_url(cleaned_test_url)

    if parsed_test.get_backend_name() != "mysql":
        raise RuntimeError(
            f"Refusing to run tests: TEST_DATABASE_URL must use MySQL, "
            f"got '{parsed_test.get_backend_name()}'."
        )

    test_db_name = (parsed_test.database or "").strip()
    if not test_db_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing to run tests: database name '{test_db_name}' in TEST_DATABASE_URL "
            "must end with '_test'."
        )

    if real_database_url and real_database_url.strip():
        cleaned_real_url = real_database_url.strip()
        parsed_real = make_url(cleaned_real_url)
        if cleaned_test_url == cleaned_real_url or (
            (parsed_test.host or "localhost") == (parsed_real.host or "localhost")
            and (parsed_test.port or 3306) == (parsed_real.port or 3306)
            and test_db_name == (parsed_real.database or "").strip()
        ):
            raise RuntimeError(
                "Refusing to run tests: TEST_DATABASE_URL must point to a separate "
                "database from DATABASE_URL."
            )

    return cleaned_test_url


def get_validated_test_database_url() -> str:
    """Load .env and validate TEST_DATABASE_URL (never falling back to DATABASE_URL)."""
    load_dotenv(PROJECT_ROOT / ".env")
    return validate_test_database_url(
        os.getenv("TEST_DATABASE_URL"),
        os.getenv("DATABASE_URL"),
    )


def pytest_sessionstart(session: pytest.Session) -> None:  # noqa: ARG001
    """Refuse to start the test session unless TEST_DATABASE_URL passes safety checks."""
    try:
        get_validated_test_database_url()
    except RuntimeError as exc:
        raise pytest.UsageError(str(exc)) from exc


class ASGITestResponse:
    """Minimal HTTP-like response object returned by ASGITestClient."""

    def __init__(self, status_code: int, headers: dict[str, str], body: bytes) -> None:
        self.status_code = status_code
        self.headers = headers
        self.content = body

    @property
    def text(self) -> str:
        """Decode response body as UTF-8."""
        return self.content.decode("utf-8")

    def json(self) -> Any:
        """Parse response body as JSON."""
        return json.loads(self.text)


class ASGITestClient:
    """In-process ASGI test client with FastAPI lifespan support."""

    def __init__(self, asgi_app: Any) -> None:
        self.app = asgi_app
        self._portal_cm: Any = None
        self._portal: Any = None
        self._shutdown_event: anyio.Event | None = None
        self._lifespan_done: anyio.Event | None = None
        self._lifespan_task: asyncio.Task[None] | None = None

    def __enter__(self) -> "ASGITestClient":
        self._portal_cm = start_blocking_portal()
        self._portal = self._portal_cm.__enter__()
        self._portal.call(self._start_lifespan)
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if self._portal is not None:
                self._portal.call(self._stop_lifespan)
        finally:
            if self._portal_cm is not None:
                self._portal_cm.__exit__(exc_type, exc_val, exc_tb)

    async def _start_lifespan(self) -> None:
        startup_complete = anyio.Event()
        self._shutdown_event = anyio.Event()
        self._lifespan_done = anyio.Event()
        startup_error: list[str] = []
        sent_startup = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_startup
            if not sent_startup:
                sent_startup = True
                return {"type": "lifespan.startup"}
            assert self._shutdown_event is not None
            await self._shutdown_event.wait()
            return {"type": "lifespan.shutdown"}

        async def send(message: dict[str, Any]) -> None:
            msg_type = message["type"]
            if msg_type == "lifespan.startup.complete":
                startup_complete.set()
            elif msg_type == "lifespan.startup.failed":
                startup_error.append(message.get("message", "Lifespan startup failed"))
                startup_complete.set()
            elif msg_type in {"lifespan.shutdown.complete", "lifespan.shutdown.failed"}:
                assert self._lifespan_done is not None
                self._lifespan_done.set()

        scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}}
        self._lifespan_task = asyncio.create_task(self.app(scope, receive, send))
        await startup_complete.wait()
        if startup_error:
            raise RuntimeError(startup_error[0])

    async def _stop_lifespan(self) -> None:
        if self._shutdown_event is not None:
            self._shutdown_event.set()
        if self._lifespan_done is not None:
            with anyio.fail_after(5.0):
                await self._lifespan_done.wait()
        if self._lifespan_task is not None:
            await self._lifespan_task

    async def _asgi_request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> ASGITestResponse:
        split_url = urlsplit(path)
        clean_path = split_url.path
        merged_query: list[tuple[str, Any]] = parse_qsl(split_url.query, keep_blank_values=True)
        for k, v in (params or {}).items():
            if v is not None:
                merged_query.append((k, v))
        query_string = urlencode(merged_query, doseq=True).encode("ascii")

        headers: list[tuple[bytes, bytes]] = [(b"host", b"testserver")]
        body_bytes = b""
        if json_body is not None:
            body_bytes = json.dumps(json_body).encode("utf-8")
            headers.append((b"content-type", b"application/json"))
            headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": clean_path,
            "raw_path": clean_path.encode("ascii"),
            "query_string": query_string,
            "headers": headers,
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        request_sent = False
        response_finished = anyio.Event()
        status_code = 500
        resp_headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            await response_finished.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code, resp_headers
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                resp_headers = {
                    k.decode("latin-1").lower(): v.decode("latin-1")
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    response_finished.set()

        try:
            await self.app(scope, receive, send)
        finally:
            response_finished.set()
        return ASGITestResponse(status_code, resp_headers, b"".join(chunks))

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> ASGITestResponse:
        """Execute an HTTP request against the ASGI app."""
        assert self._portal is not None
        return self._portal.call(self._asgi_request, method, path, params, json)

    def get(self, path: str, *, params: dict[str, Any] | None = None) -> ASGITestResponse:
        """Execute an HTTP GET request."""
        return self.request("GET", path, params=params)

    def post(self, path: str, *, json: dict[str, Any] | None = None) -> ASGITestResponse:
        """Execute an HTTP POST request."""
        return self.request("POST", path, json=json)

    def put(self, path: str, *, json: dict[str, Any] | None = None) -> ASGITestResponse:
        """Execute an HTTP PUT request."""
        return self.request("PUT", path, json=json)

    def delete(self, path: str) -> ASGITestResponse:
        """Execute an HTTP DELETE request."""
        return self.request("DELETE", path)


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Return the validated TEST_DATABASE_URL for the test session."""
    return get_validated_test_database_url()


@pytest.fixture(scope="session")
def db_engine(test_db_url: str) -> Generator[Engine, None, None]:
    """Create tables once before the test session and dispose the engine afterward."""
    engine = create_db_engine(test_db_url)
    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    """Provide a SQLAlchemy session factory bound to the test database."""
    return create_session_factory(db_engine)


def _truncate_all_rows(db: Session) -> None:
    db.execute(delete(NetWorthSnapshot))
    db.execute(delete(BudgetAlertSent))
    db.execute(delete(Budget))
    db.execute(delete(BalanceAlert))
    db.execute(delete(RecurringOccurrence))
    db.execute(delete(RecurringTransfer))
    db.execute(delete(GoalReminderSent))
    db.execute(delete(Goal))
    db.execute(delete(AlertLog))
    db.execute(delete(PriceHistory))
    db.execute(delete(StopLossRule))
    db.execute(delete(StockTrade))
    db.execute(delete(Stock))
    db.execute(delete(Setting))
    db.execute(delete(Transaction))
    db.execute(delete(Category))
    db.execute(delete(Account))
    db.commit()


@pytest.fixture(autouse=True)
def clean_tables_between_tests(session_factory: sessionmaker[Session]) -> Generator[None, None, None]:
    """Clean all rows and re-seed fresh data before every test."""
    with session_factory() as db:
        _truncate_all_rows(db)
        seed_data(db)
    yield
    with session_factory() as db:
        _truncate_all_rows(db)


@pytest.fixture()
def client(test_db_url: str) -> Generator[ASGITestClient, None, None]:
    """Yield a FastAPI test client backed by TEST_DATABASE_URL."""
    test_app = create_app(database_url=test_db_url, enable_scheduler=False)
    with ASGITestClient(test_app) as test_client:
        yield test_client
