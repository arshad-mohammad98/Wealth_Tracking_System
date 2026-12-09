"""Phase 3 tests: live price fetching, stop-loss rules, scheduler, and Telegram alerts."""

import datetime
from decimal import Decimal
from unittest.mock import Mock, patch

import pandas as pd
import requests
from sqlalchemy.orm import Session, sessionmaker

from backend import portfolio_services
from backend.models import Stock
from backend.scheduler import run_monitoring_cycle, should_run_monitoring
from backend.services.prices import refresh_all_prices
from backend.services.rules import evaluate_stop_loss_rule
from backend.time_utils import IST, UTC
from tests.conftest import ASGITestClient


def _ist_to_utc_naive(year: int, month: int, day: int, hour: int, minute: int) -> datetime.datetime:
    return (
        datetime.datetime(year, month, day, hour, minute, tzinfo=IST)
        .astimezone(UTC)
        .replace(tzinfo=None)
    )


def _accounts_by_name(client: ASGITestClient) -> dict[str, dict]:
    return {a["name"]: a for a in client.get("/accounts").json()}


def _categories_by_name(client: ASGITestClient) -> dict[str, dict]:
    return {c["name"]: c for c in client.get("/categories").json()}


def _fund_broker(client: ASGITestClient, amount: str) -> None:
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": amount,
            "type": "income",
            "account_id": accounts["Bank A"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": amount,
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
        },
    )


def _create_stock(
    client: ASGITestClient,
    *,
    symbol: str,
    yahoo_symbol: str | None,
    name: str,
    risk_tier: str,
    target_pct: str,
    current_price: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "symbol": symbol,
        "yahoo_symbol": yahoo_symbol,
        "name": name,
        "risk_tier": risk_tier,
        "target_pct": target_pct,
    }
    if current_price is not None:
        payload["current_price"] = current_price
    resp = client.post("/stocks", json=payload)
    assert resp.status_code == 201
    return resp.json()


def test_fixed_stop_loss_boundary_triggers_and_does_not_trigger_just_above() -> None:
    """Fixed stop-loss triggers at <= avg*(1 - pct/100) and stays untriggered just above."""
    market_now = _ist_to_utc_naive(2026, 12, 9, 11, 0)  # Wednesday 11:00 IST

    # Boundary just above: avg 100.00, stop 8% -> trigger 92.00; at 92.01 -> NEAR, not triggered
    just_above = evaluate_stop_loss_rule(
        quantity_held=10,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("92.01"),
        highest_price_since_buy=Decimal("100.00"),
        stop_loss_pct=Decimal("8.00"),
        is_active=True,
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert just_above.triggered is False
    assert just_above.status == "NEAR"
    assert just_above.stop_loss_price == Decimal("92.00")

    # Exact boundary: at 92.00 -> triggered
    at_boundary = evaluate_stop_loss_rule(
        quantity_held=10,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("92.00"),
        highest_price_since_buy=Decimal("100.00"),
        stop_loss_pct=Decimal("8.00"),
        is_active=True,
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert at_boundary.triggered is True
    assert at_boundary.rule_type == "stop_loss"
    assert at_boundary.reference_price == Decimal("100.00")
    assert at_boundary.change_pct == Decimal("-8.00")
    assert at_boundary.status == "TRIGGERED"


def test_trailing_stop_uses_highest_and_resets_after_full_sell(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Trailing stop tracks highest price since buy and resets on full sell and new buy."""
    _fund_broker(client, "10000.00")
    rel = _create_stock(
        client,
        symbol="RELIANCE",
        yahoo_symbol="RELIANCE.NS",
        name="Reliance Industries",
        risk_tier="moderate",
        target_pct="100.00",
    )
    # Default moderate stop-loss is 8%
    rule = client.get(f"/stocks/{rel['id']}/rule").json()
    assert Decimal(rule["stop_loss_pct"]) == Decimal("8.00")

    client.put(
        f"/stocks/{rel['id']}/rule",
        json={
            "stop_loss_pct": "15.00",
            "trailing_pct": "10.00",
            "is_active": True,
            "cooldown_hours": 24,
        },
    )

    # Buy 5 shares @ 100.00 -> highest_price_since_buy starts at 100.00
    client.post(
        "/stock-trades",
        json={
            "stock_id": rel["id"],
            "side": "buy",
            "trade_date": "2026-12-01",
            "quantity": 5,
            "price": "100.00",
        },
    )
    # Manual price rise to 200.00 updates highest_price_since_buy -> 200.00
    client.put(f"/stocks/{rel['id']}/price", json={"current_price": "200.00"})
    stock_data = client.get("/stocks").json()[0]
    assert Decimal(stock_data["highest_price_since_buy"]) == Decimal("200.00")

    # Drop to 180.00 (10% below 200.00, while still +80% above avg 100.00) -> trailing triggers!
    market_now = _ist_to_utc_naive(2026, 12, 9, 11, 0)
    res = evaluate_stop_loss_rule(
        quantity_held=5,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("180.00"),
        highest_price_since_buy=Decimal("200.00"),
        stop_loss_pct=Decimal("15.00"),
        trailing_pct=Decimal("10.00"),
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert res.triggered is True
    assert res.rule_type == "trailing"
    assert res.reference_price == Decimal("200.00")
    assert res.change_pct == Decimal("-10.00")

    # Full sell of all 5 shares resets highest_price_since_buy to None
    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": rel["id"],
                "side": "sell",
                "trade_date": "2026-12-02",
                "quantity": 5,
                "price": "180.00",
            },
        ).status_code
        == 201
    )
    with session_factory() as db:
        s_row = db.get(Stock, rel["id"])
        assert s_row is not None
        assert s_row.highest_price_since_buy is None

    # Opening a fresh position at 120.00 sets highest_price_since_buy to 120.00 (not old 200.00)
    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": rel["id"],
                "side": "buy",
                "trade_date": "2026-12-03",
                "quantity": 2,
                "price": "120.00",
            },
        ).status_code
        == 201
    )
    with session_factory() as db:
        s_row = db.get(Stock, rel["id"])
        assert s_row is not None
        assert s_row.highest_price_since_buy == Decimal("120.00")


def test_profit_target_triggers() -> None:
    """Profit target triggers when current price >= avg_buy_price * (1 + pct/100)."""
    market_now = _ist_to_utc_naive(2026, 12, 9, 11, 0)

    below = evaluate_stop_loss_rule(
        quantity_held=5,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("119.99"),
        highest_price_since_buy=Decimal("119.99"),
        stop_loss_pct=Decimal("5.00"),
        profit_target_pct=Decimal("20.00"),
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert below.triggered is False

    hit = evaluate_stop_loss_rule(
        quantity_held=5,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("120.00"),
        highest_price_since_buy=Decimal("120.00"),
        stop_loss_pct=Decimal("5.00"),
        profit_target_pct=Decimal("20.00"),
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert hit.triggered is True
    assert hit.rule_type == "profit_target"
    assert hit.reference_price == Decimal("100.00")
    assert hit.change_pct == Decimal("20.00")
    assert hit.status == "TRIGGERED"


def test_cooldown_prevents_duplicate_alerts_and_reset_clears_it(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Cooldown suppresses repeat alerts until cooldown expires or /rules/{id}/reset runs."""
    _fund_broker(client, "5000.00")
    tcs = _create_stock(
        client,
        symbol="TCS",
        yahoo_symbol="TCS.NS",
        name="Tata Consultancy Services",
        risk_tier="safe",
        target_pct="100.00",
    )
    # Default safe stop-loss is 5%
    rule = client.get(f"/stocks/{tcs['id']}/rule").json()
    assert Decimal(rule["stop_loss_pct"]) == Decimal("5.00")

    client.post(
        "/stock-trades",
        json={
            "stock_id": tcs["id"],
            "side": "buy",
            "trade_date": "2026-12-01",
            "quantity": 10,
            "price": "100.00",
        },
    )

    market_t1 = _ist_to_utc_naive(2026, 12, 9, 10, 0)
    market_t2 = _ist_to_utc_naive(2026, 12, 9, 10, 10)
    market_t3 = _ist_to_utc_naive(2026, 12, 9, 10, 20)

    def fake_fetcher(_symbols: list[str]) -> tuple[dict[str, Decimal], dict[str, str]]:
        return {"TCS.NS": Decimal("94.00")}, {}

    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-bot-token", "TELEGRAM_CHAT_ID": "123456"},
        ),
        patch("backend.services.notify.requests.post") as mock_post,
    ):
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True}
        mock_post.return_value = mock_resp

        # First cycle fires 1 alert
        r1 = run_monitoring_cycle(session_factory, force=True, now_utc=market_t1, fetcher=fake_fetcher)
        assert r1 is not None
        assert r1.alerts_created == 1
        assert r1.alerts_sent_ok == 1
        assert mock_post.call_count == 1
        sent_text = mock_post.call_args.kwargs["json"]["text"]
        assert "Tata Consultancy Services (TCS)" in sent_text
        assert "IST" in sent_text
        assert "Alert only. No order was placed." in sent_text

        # Second cycle within 24h cooldown does NOT fire duplicate alert
        r2 = run_monitoring_cycle(session_factory, force=True, now_utc=market_t2, fetcher=fake_fetcher)
        assert r2 is not None
        assert r2.alerts_created == 0
        assert mock_post.call_count == 1

        # Reset cooldown via API -> next cycle fires again
        reset_resp = client.post(f"/rules/{rule['id']}/reset")
        assert reset_resp.status_code == 200
        assert reset_resp.json()["last_alerted_at"] is None

        r3 = run_monitoring_cycle(session_factory, force=True, now_utc=market_t3, fetcher=fake_fetcher)
        assert r3 is not None
        assert r3.alerts_created == 1
        assert mock_post.call_count == 2


def test_no_alert_when_qty_zero_rule_inactive_or_price_stale() -> None:
    """No alert fires when quantity_held == 0, rule is inactive, or price is stale."""
    market_now = _ist_to_utc_naive(2026, 12, 9, 11, 0)
    stale_time = market_now - datetime.timedelta(minutes=31)

    no_qty = evaluate_stop_loss_rule(
        quantity_held=0,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("50.00"),
        highest_price_since_buy=None,
        stop_loss_pct=Decimal("5.00"),
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert no_qty.triggered is False
    assert no_qty.status == "NO_HOLDING"

    inactive = evaluate_stop_loss_rule(
        quantity_held=5,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("50.00"),
        highest_price_since_buy=Decimal("100.00"),
        stop_loss_pct=Decimal("5.00"),
        is_active=False,
        price_updated_at=market_now,
        now_utc=market_now,
    )
    assert inactive.triggered is False
    assert inactive.status == "INACTIVE"

    stale = evaluate_stop_loss_rule(
        quantity_held=5,
        avg_buy_price=Decimal("100.00"),
        current_price=Decimal("50.00"),
        highest_price_since_buy=Decimal("100.00"),
        stop_loss_pct=Decimal("5.00"),
        is_active=True,
        price_updated_at=stale_time,
        now_utc=market_now,
    )
    assert stale.triggered is False
    assert stale.reason == "Price is stale."


def test_bad_price_data_rejected_and_30pct_jump_needs_confirming_fetch(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Price <= 0 is rejected; >30% jump is not saved on first sight until second fetch confirms."""
    _fund_broker(client, "5000.00")
    infy = _create_stock(
        client,
        symbol="INFY",
        yahoo_symbol="INFY.NS",
        name="Infosys",
        risk_tier="moderate",
        target_pct="100.00",
        current_price="100.00",
    )

    t1 = _ist_to_utc_naive(2026, 12, 9, 10, 0)
    t2 = _ist_to_utc_naive(2026, 12, 9, 10, 5)
    t3 = _ist_to_utc_naive(2026, 12, 9, 10, 10)

    # 1. Mock yfinance returning <= 0 -> rejected, price stays 100.00
    bad_df = pd.DataFrame({"Close": [0.0]})
    with session_factory() as db, patch("backend.services.prices.yf.download", return_value=bad_df):
        updated, _skipped, errors, _, _ = refresh_all_prices(db, now_utc=t1)
        assert updated == []
        assert "INFY" in errors

    assert Decimal(client.get("/stocks").json()[0]["current_price"]) == Decimal("100.00")
    assert len(client.get(f"/prices/history?stock_id={infy['id']}").json()) == 1

    # 2. First sight of +50% jump (100.00 -> 150.00): NOT saved on first sight
    jump_df = pd.DataFrame({"Close": [150.0]})
    with session_factory() as db, patch("backend.services.prices.yf.download", return_value=jump_df):
        updated, skipped, errors, _, _ = refresh_all_prices(db, now_utc=t2)
        assert updated == []
        assert "INFY" in skipped
        assert errors == {}

    assert Decimal(client.get("/stocks").json()[0]["current_price"]) == Decimal("100.00")
    assert len(client.get(f"/prices/history?stock_id={infy['id']}").json()) == 1

    # 3. Second confirming fetch (150.50 within 5% of pending 150.00): confirmed & saved!
    confirm_df = pd.DataFrame({"Close": [150.5]})
    with session_factory() as db, patch("backend.services.prices.yf.download", return_value=confirm_df):
        updated, skipped, errors, _, _ = refresh_all_prices(db, now_utc=t3)
        assert updated == ["INFY"]
        assert skipped == {}
        assert errors == {}

    assert Decimal(client.get("/stocks").json()[0]["current_price"]) == Decimal("150.50")
    assert len(client.get(f"/prices/history?stock_id={infy['id']}").json()) == 2


def test_scheduler_skips_weekends_outside_market_hours_and_when_paused(
    session_factory: sessionmaker[Session],
) -> None:
    """Scheduler skips Sat/Sun, before 09:15 / after 15:30 IST, and paused state."""
    sat_morning = _ist_to_utc_naive(2026, 12, 12, 11, 0)  # Saturday
    sun_morning = _ist_to_utc_naive(2026, 12, 13, 11, 0)  # Sunday
    wed_before = _ist_to_utc_naive(2026, 12, 9, 9, 14)    # Wed 09:14 IST
    wed_after = _ist_to_utc_naive(2026, 12, 9, 15, 31)    # Wed 15:31 IST
    wed_open = _ist_to_utc_naive(2026, 12, 9, 9, 15)      # Wed 09:15 IST
    wed_close = _ist_to_utc_naive(2026, 12, 9, 15, 30)    # Wed 15:30 IST

    assert should_run_monitoring(sat_morning, is_paused=False)[0] is False
    assert should_run_monitoring(sun_morning, is_paused=False)[0] is False
    assert should_run_monitoring(wed_before, is_paused=False)[0] is False
    assert should_run_monitoring(wed_after, is_paused=False)[0] is False
    assert should_run_monitoring(wed_open, is_paused=False)[0] is True
    assert should_run_monitoring(wed_close, is_paused=False)[0] is True
    assert should_run_monitoring(wed_open, is_paused=True)[0] is False

    # Confirm run_monitoring_cycle returns None without calling fetcher outside market hours
    fetcher_mock = Mock()
    assert run_monitoring_cycle(session_factory, now_utc=sat_morning, fetcher=fetcher_mock) is None
    assert run_monitoring_cycle(session_factory, now_utc=wed_before, fetcher=fetcher_mock) is None
    fetcher_mock.assert_not_called()


def test_telegram_failure_is_logged_and_retries_next_cycle_without_crashing(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Telegram network failure logs sent_ok=False, never crashes, and retries on next cycle."""
    _fund_broker(client, "5000.00")
    s = _create_stock(
        client,
        symbol="SBIN",
        yahoo_symbol="SBIN.NS",
        name="State Bank of India",
        risk_tier="high",
        target_pct="100.00",
    )
    client.post(
        "/stock-trades",
        json={
            "stock_id": s["id"],
            "side": "buy",
            "trade_date": "2026-12-01",
            "quantity": 10,
            "price": "100.00",
        },
    )

    t1 = _ist_to_utc_naive(2026, 12, 9, 11, 0)
    t2 = _ist_to_utc_naive(2026, 12, 9, 11, 5)
    t3 = _ist_to_utc_naive(2026, 12, 9, 11, 10)

    def low_price_fetcher(_syms: list[str]) -> tuple[dict[str, Decimal], dict[str, str]]:
        return {"SBIN.NS": Decimal("80.00")}, {}

    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "99999"},
        ),
        patch(
            "backend.services.notify.requests.post",
            side_effect=requests.Timeout("Telegram timed out"),
        ),
    ):
        res1 = run_monitoring_cycle(session_factory, force=True, now_utc=t1, fetcher=low_price_fetcher)
        assert res1 is not None
        assert res1.alerts_created == 1
        assert res1.alerts_sent_ok == 0

    alerts_after_fail = client.get("/alerts").json()
    assert len(alerts_after_fail) == 1
    assert alerts_after_fail[0]["sent_ok"] is False
    assert alerts_after_fail[0]["rule_type"] == "stop_loss"

    # Because send failed, cooldown was NOT set, so next cycle retries and succeeds
    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "99999"},
        ),
        patch("backend.services.notify.requests.post") as mock_post,
    ):
        ok_resp = Mock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {"ok": True}
        mock_post.return_value = ok_resp

        res2 = run_monitoring_cycle(session_factory, force=True, now_utc=t2, fetcher=low_price_fetcher)
        assert res2 is not None
        assert res2.alerts_created == 1
        assert res2.alerts_sent_ok == 1

    alerts_after_retry = client.get("/alerts").json()
    assert len(alerts_after_retry) == 2
    assert alerts_after_retry[0]["sent_ok"] is True

    # 3 consecutive fetch errors during market hours emit 1 fetch_error alert per IST day
    def err_fetcher(_syms: list[str]) -> tuple[dict[str, Decimal], dict[str, str]]:
        return {}, {"SBIN.NS": "Yahoo timeout"}

    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
        for idx in range(4):
            run_monitoring_cycle(
                session_factory,
                force=True,
                now_utc=t3 + datetime.timedelta(minutes=5 * idx),
                fetcher=err_fetcher,
            )

    op_alerts = client.get("/alerts", params={"rule_type": "fetch_error"}).json()
    assert len(op_alerts) == 1
    assert op_alerts[0]["sent_ok"] is False

    # Verify /monitoring/status & /alerts/test endpoints
    mon_status = client.get("/monitoring/status").json()
    assert mon_status["status"] == "running"
    assert mon_status["last_run_at"] is not None

    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
        test_alert = client.post("/alerts/test").json()
        assert test_alert["sent_ok"] is False
        assert "not configured" in test_alert["detail"].lower()
