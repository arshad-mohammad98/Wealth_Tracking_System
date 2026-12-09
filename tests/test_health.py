"""Tests for the /health endpoint and frontend health check helper."""

from unittest.mock import Mock, patch

import pytest
import requests

from backend.main import health
from frontend.app import fetch_health
from tests.conftest import ASGITestClient


def test_health_handler_returns_ok() -> None:
    """Direct call to the health handler returns the expected payload."""
    assert health() == {"status": "ok"}


def test_health_endpoint_returns_ok(client: ASGITestClient) -> None:
    """GET /health returns HTTP 200 with {'status': 'ok'}."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_frontend_fetch_health_reads_backend() -> None:
    """Frontend helper calls /health and parses the JSON response."""
    mock_resp = Mock()
    mock_resp.json.return_value = {"status": "ok"}
    with patch("frontend.app.requests.get", return_value=mock_resp) as mock_get:
        payload = fetch_health("http://127.0.0.1:8000/")

    mock_get.assert_called_once_with("http://127.0.0.1:8000/health", timeout=5.0)
    mock_resp.raise_for_status.assert_called_once()
    assert payload == {"status": "ok"}


def test_frontend_fetch_health_raises_when_unreachable() -> None:
    """Frontend helper propagates RequestException when backend is unreachable."""
    with patch(
        "frontend.app.requests.get",
        side_effect=requests.ConnectionError("Connection refused"),
    ):
        with pytest.raises(requests.RequestException):
            fetch_health("http://127.0.0.1:9", timeout=0.5)
