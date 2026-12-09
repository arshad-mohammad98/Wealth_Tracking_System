"""HTTP client helpers for calling the FastAPI backend."""

import datetime
from typing import Any

import requests


class BackendAPIError(Exception):
    """Raised when the backend rejects a request or cannot be reached."""


def _extract_error_detail(response: requests.Response) -> str:
    """Extract a readable error message from a FastAPI error response."""
    try:
        data = response.json()
    except ValueError:
        return response.text.strip() or f"Backend returned HTTP {response.status_code}."

    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail
    if isinstance(detail, list):
        messages: list[str] = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(part) for part in item.get("loc", []) if part != "body")
                msg = str(item.get("msg", "Invalid input"))
                messages.append(f"{loc}: {msg}" if loc else msg)
            else:
                messages.append(str(item))
        if messages:
            return "; ".join(messages)
    return f"Backend returned HTTP {response.status_code}."


class BackendClient:
    """Typed wrapper around the Wealth_Tracking_System FastAPI endpoints."""

    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(
                method,
                url,
                params=params,
                json=json_body,
                timeout=timeout if timeout is not None else self.timeout,
            )
        except requests.RequestException as exc:
            raise BackendAPIError(f"Could not reach backend at {self.base_url}: {exc}") from exc

        if response.status_code >= 400:
            raise BackendAPIError(_extract_error_detail(response))

        try:
            return response.json()
        except ValueError as exc:
            raise BackendAPIError("Backend returned an invalid JSON response.") from exc

    def get_health(self) -> dict[str, Any]:
        """Fetch backend /health status."""
        return self._request("GET", "/health")

    def get_accounts(self) -> list[dict[str, Any]]:
        """Fetch all active accounts with current balances."""
        return self._request("GET", "/accounts")

    def get_summary(self) -> dict[str, Any]:
        """Fetch bucket balances, broker cash, holdings value, and total net worth."""
        return self._request("GET", "/summary")

    def get_categories(self, kind: str | None = None) -> list[dict[str, Any]]:
        """Fetch categories optionally filtered by kind."""
        params = {"kind": kind} if kind else None
        return self._request("GET", "/categories", params=params)

    def create_transaction(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a transaction via POST /transactions."""
        return self._request("POST", "/transactions", json_body=payload)

    def list_transactions(
        self,
        *,
        start_date: datetime.date | None = None,
        end_date: datetime.date | None = None,
        account_id: int | None = None,
        tx_type: str | None = None,
        category_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch filtered transactions ordered newest first."""
        params: dict[str, Any] = {}
        if start_date is not None:
            params["start_date"] = start_date.isoformat()
        if end_date is not None:
            params["end_date"] = end_date.isoformat()
        if account_id is not None:
            params["account_id"] = account_id
        if tx_type is not None:
            params["type"] = tx_type
        if category_id is not None:
            params["category_id"] = category_id
        return self._request("GET", "/transactions", params=params)

    def delete_transaction(self, transaction_id: int) -> dict[str, Any]:
        """Delete a transaction by ID."""
        return self._request("DELETE", f"/transactions/{transaction_id}")

    def get_period_report(
        self,
        *,
        start_date: datetime.date | None = None,
        end_date: datetime.date | None = None,
    ) -> dict[str, Any]:
        """Fetch income, expense, net, and category expense totals for a date range."""
        params: dict[str, str] = {}
        if start_date is not None:
            params["start_date"] = start_date.isoformat()
        if end_date is not None:
            params["end_date"] = end_date.isoformat()
        return self._request("GET", "/report/period", params=params)

    # ---- Phase 2: Portfolio, Stocks, Trades & Settings ----

    def get_stocks(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        """Fetch tracked stocks."""
        params = {"active_only": "true"} if active_only else None
        return self._request("GET", "/stocks", params=params)

    def create_stock(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Register a new stock via POST /stocks."""
        return self._request("POST", "/stocks", json_body=payload)

    def update_stock(self, stock_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Update stock metadata via PUT /stocks/{id}."""
        return self._request("PUT", f"/stocks/{stock_id}", json_body=payload)

    def update_stock_price(self, stock_id: int, current_price: str) -> dict[str, Any]:
        """Manually update stock current price via PUT /stocks/{id}/price."""
        return self._request(
            "PUT",
            f"/stocks/{stock_id}/price",
            json_body={"current_price": current_price},
        )

    def create_stock_trade(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record a manual stock buy/sell via POST /stock-trades."""
        return self._request("POST", "/stock-trades", json_body=payload)

    def list_stock_trades(
        self,
        *,
        stock_id: int | None = None,
        side: str | None = None,
        start_date: datetime.date | None = None,
        end_date: datetime.date | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch filtered stock trades ordered newest first."""
        params: dict[str, Any] = {}
        if stock_id is not None:
            params["stock_id"] = stock_id
        if side is not None:
            params["side"] = side
        if start_date is not None:
            params["start_date"] = start_date.isoformat()
        if end_date is not None:
            params["end_date"] = end_date.isoformat()
        return self._request("GET", "/stock-trades", params=params)

    def delete_stock_trade(self, trade_id: int) -> dict[str, Any]:
        """Delete a stock trade by ID."""
        return self._request("DELETE", f"/stock-trades/{trade_id}")

    def get_portfolio(self) -> dict[str, Any]:
        """Fetch computed holdings, P/L, allocation drift, affordability, and rule status."""
        return self._request("GET", "/portfolio")

    def get_settings(self) -> dict[str, Any]:
        """Fetch portfolio and monitoring settings."""
        return self._request("GET", "/settings")

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Update portfolio or monitoring settings."""
        return self._request("PUT", "/settings", json_body=payload)

    # ---- Phase 3: Rules, Live Prices, Alerts & Monitoring ----

    def get_stock_rule(self, stock_id: int) -> dict[str, Any]:
        """Fetch stop-loss rule for a stock."""
        return self._request("GET", f"/stocks/{stock_id}/rule")

    def update_stock_rule(self, stock_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Create or update a stock's stop-loss rule."""
        return self._request("PUT", f"/stocks/{stock_id}/rule", json_body=payload)

    def reset_rule(self, rule_id: int) -> dict[str, Any]:
        """Clear last_alerted_at on a rule."""
        return self._request("POST", f"/rules/{rule_id}/reset")

    def refresh_prices(self) -> dict[str, Any]:
        """Trigger manual price refresh and rule evaluation."""
        return self._request("POST", "/prices/refresh", timeout=30.0)

    def get_price_history(self, stock_id: int | None = None) -> list[dict[str, Any]]:
        """Fetch price history points chronologically."""
        params = {"stock_id": stock_id} if stock_id is not None else None
        return self._request("GET", "/prices/history", params=params)

    def list_alerts(
        self,
        *,
        stock_id: int | None = None,
        rule_type: str | None = None,
        start_date: datetime.date | None = None,
        end_date: datetime.date | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch filtered alerts log entries newest first."""
        params: dict[str, Any] = {}
        if stock_id is not None:
            params["stock_id"] = stock_id
        if rule_type is not None:
            params["rule_type"] = rule_type
        if start_date is not None:
            params["start_date"] = start_date.isoformat()
        if end_date is not None:
            params["end_date"] = end_date.isoformat()
        return self._request("GET", "/alerts", params=params)

    def send_test_alert(self) -> dict[str, Any]:
        """Send a test Telegram notification."""
        return self._request("POST", "/alerts/test", timeout=15.0)

    def get_monitoring_status(self) -> dict[str, Any]:
        """Fetch monitoring scheduler status."""
        return self._request("GET", "/monitoring/status")
