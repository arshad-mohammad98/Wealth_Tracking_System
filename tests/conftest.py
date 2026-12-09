"""Pytest configuration and isolated temporary DB test client."""

import asyncio
from collections.abc import Generator
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlencode

import anyio
from anyio.from_thread import start_blocking_portal
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.main import create_app  # noqa: E402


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
        query_items = {k: v for k, v in (params or {}).items() if v is not None}
        query_string = urlencode(query_items, doseq=True).encode("ascii")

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
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query_string,
            "headers": headers,
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        request_sent = False
        status_code = 500
        resp_headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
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

        await self.app(scope, receive, send)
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

    def delete(self, path: str) -> ASGITestResponse:
        """Execute an HTTP DELETE request."""
        return self.request("DELETE", path)


@pytest.fixture()
def test_db_url(tmp_path: Path) -> str:
    """Return an isolated temporary SQLite database URL for each test."""
    db_file = tmp_path / "test_wealth.db"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture()
def client(test_db_url: str) -> Generator[ASGITestClient, None, None]:
    """Yield a FastAPI test client backed by a fresh temporary SQLite database."""
    test_app = create_app(database_url=test_db_url)
    with ASGITestClient(test_app) as test_client:
        yield test_client
