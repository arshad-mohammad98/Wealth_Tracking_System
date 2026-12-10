"""Tests for the /health endpoint."""

from tests.conftest import ASGITestClient


def test_health_endpoint_returns_ok_and_connected(client: ASGITestClient) -> None:
    """GET /health checks DB connectivity and returns status ok + database connected."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
