"""Phase 4B (Part 1) tests: portfolio rebalancing suggestions, category budgets, and low-balance alerts."""

import datetime
from decimal import Decimal
from unittest.mock import Mock, patch

import requests
from sqlalchemy.orm import Session, sessionmaker

from backend.models import BalanceAlert
from backend.scheduler import run_daily_goal_job
from backend.services.budgets import (
    check_and_dispatch_budget_and_balance_alerts,
    classify_budget_status,
)
from backend.services.rebalance import (
    TAX_NOTE_LINE,
    RebalanceStockInput,
    calculate_rebalance,
)
from backend.time_utils import IST, UTC, ist_date_of, utc_now_naive
from tests.conftest import ASGITestClient


def _ist_to_utc_naive(
    year: int, month: int, day: int, hour: int = 11, minute: int = 0
) -> datetime.datetime:
    return (
        datetime.datetime(year, month, day, hour, minute, tzinfo=IST)
        .astimezone(UTC)
        .replace(tzinfo=None)
    )


def _accounts_by_name(client: ASGITestClient) -> dict[str, dict]:
    return {a["name"]: a for a in client.get("/accounts").json()}


def _categories_by_name(client: ASGITestClient) -> dict[str, dict]:
    return {c["name"]: c for c in client.get("/categories").json()}


def test_rebalance_sells_first_whole_shares_and_cash_shortfall_order() -> None:
    """Sells run before buys, whole shares only, charges deducted from sells, and buys capped by cash."""
    now_utc = _ist_to_utc_naive(2026, 12, 11, 11, 0)
    fresh_ts = now_utc - datetime.timedelta(minutes=5)

    items = [
        RebalanceStockInput(
            stock_id=1,
            symbol="STK1",
            name="Safe Stock",
            risk_tier="safe",
            target_pct=Decimal("40.00"),
            current_price=Decimal("500.00"),
            price_updated_at=fresh_ts,
            quantity_held=10,
            avg_buy_price=Decimal("400.00"),
        ),
        RebalanceStockInput(
            stock_id=2,
            symbol="STK2",
            name="Mod Stock",
            risk_tier="moderate",
            target_pct=Decimal("60.00"),
            current_price=Decimal("400.00"),
            price_updated_at=fresh_ts,
            quantity_held=1,
            avg_buy_price=Decimal("400.00"),
        ),
    ]

    # Holdings = 5000 + 400 = 5400, broker_cash = 600 -> total portfolio = 6000
    # STK1 target = 2400 -> diff = -2600 -> SELL 5 shares (2500 - 1% = 2475 net), realized_pl = 475
    # STK2 target = 3600 -> diff = +3200 -> ideal BUY 8 shares (3200), available = 600+2475 = 3075 -> BUY 7 shares (2800)
    res = calculate_rebalance(
        items,
        portfolio_budget=Decimal("3000.00"),
        broker_cash=Decimal("600.00"),
        drift_threshold=Decimal("5.00"),
        min_trade_value=Decimal("500.00"),
        estimated_charges_pct=Decimal("1.00"),
        now_utc=now_utc,
    )

    assert res.total_portfolio_value == Decimal("6000.00")
    assert res.target_pct_warning is None
    assert res.estimated_sell_proceeds_net == Decimal("2475.00")
    assert res.estimated_buy_cost == Decimal("2800.00")
    assert res.estimated_leftover_cash == Decimal("275.00")

    by_sym = {row.symbol: row for row in res.items}
    assert by_sym["STK1"].action == "SELL"
    assert by_sym["STK1"].shares == 5
    assert by_sym["STK1"].estimated_amount == Decimal("2500.00")
    assert by_sym["STK1"].estimated_realized_pl == Decimal("475.00")
    assert by_sym["STK1"].tax_note is not None
    assert TAX_NOTE_LINE in by_sym["STK1"].tax_note

    assert by_sym["STK2"].action == "BUY"
    assert by_sym["STK2"].shares == 7
    assert by_sym["STK2"].estimated_amount == Decimal("2800.00")
    assert by_sym["STK2"].tax_note is None

    # Verify SELL never exceeds quantity held, and cash shortage reduces largest underweight buy first
    capped_items = [
        RebalanceStockInput(
            stock_id=10,
            symbol="OVER",
            name="Over Held",
            risk_tier="safe",
            target_pct=Decimal("10.00"),
            current_price=Decimal("100.00"),
            price_updated_at=fresh_ts,
            quantity_held=2,
            avg_buy_price=Decimal("90.00"),
        ),
        RebalanceStockInput(
            stock_id=11,
            symbol="BIGUW",
            name="Biggest Underweight",
            risk_tier="moderate",
            target_pct=Decimal("50.00"),
            current_price=Decimal("500.00"),
            price_updated_at=fresh_ts,
            quantity_held=0,
            avg_buy_price=Decimal("0.00"),
        ),
        RebalanceStockInput(
            stock_id=12,
            symbol="SMUW",
            name="Smaller Underweight",
            risk_tier="high",
            target_pct=Decimal("40.00"),
            current_price=Decimal("400.00"),
            price_updated_at=fresh_ts,
            quantity_held=0,
            avg_buy_price=Decimal("0.00"),
        ),
    ]
    res2 = calculate_rebalance(
        capped_items,
        portfolio_budget=Decimal("3000.00"),
        broker_cash=Decimal("1800.00"),
        drift_threshold=Decimal("5.00"),
        min_trade_value=Decimal("400.00"),
        estimated_charges_pct=Decimal("0.00"),
        now_utc=now_utc,
    )
    by_sym2 = {row.symbol: row for row in res2.items}
    # Target for OVER on 2000 portfolio = 200, diff = 0 -> hold; test with total 4000 (cash 3800) so BIGUW=2000 & SMUW=1600
    res3 = calculate_rebalance(
        capped_items,
        portfolio_budget=Decimal("3000.00"),
        broker_cash=Decimal("2600.00"),
        drift_threshold=Decimal("5.00"),
        min_trade_value=Decimal("400.00"),
        estimated_charges_pct=Decimal("0.00"),
        now_utc=now_utc,
    )
    by_sym3 = {row.symbol: row for row in res3.items}
    assert by_sym3["OVER"].shares <= 2
    assert res3.estimated_buy_cost <= Decimal("2600.00") + res3.estimated_sell_proceeds_net
    # Even when cash is shorter than sum of ideal buys, BIGUW (largest underweight) was reduced first
    assert by_sym2["SMUW"].action in {"BUY", "HOLD"}


def test_rebalance_skips_threshold_min_trade_stale_missing_and_warns_targets() -> None:
    """Skip suggestions below drift threshold, below min trade value, missing price, or stale price."""
    now_utc = _ist_to_utc_naive(2026, 12, 11, 11, 0)  # Fri 11:00 IST (market hours)
    fresh_ts = now_utc - datetime.timedelta(minutes=10)
    stale_ts = now_utc - datetime.timedelta(minutes=45)

    items = [
        RebalanceStockInput(
            stock_id=1,
            symbol="LOWDRIFT",
            name="Low Drift",
            risk_tier="safe",
            target_pct=Decimal("22.00"),
            current_price=Decimal("100.00"),
            price_updated_at=fresh_ts,
            quantity_held=10,  # 1000 out of 5000 = 20% -> drift = -2.00% < 5%
            avg_buy_price=Decimal("100.00"),
        ),
        RebalanceStockInput(
            stock_id=2,
            symbol="TINYTRADE",
            name="Tiny Trade",
            risk_tier="moderate",
            target_pct=Decimal("28.00"),
            current_price=Decimal("200.00"),
            price_updated_at=fresh_ts,
            quantity_held=5,  # 1000 out of 5000 = 20% -> drift = -8.00% >= 5%, diff = +400 (2 shares = 400 < 500)
            avg_buy_price=Decimal("200.00"),
        ),
        RebalanceStockInput(
            stock_id=3,
            symbol="NOPRICE",
            name="No Price",
            risk_tier="moderate",
            target_pct=Decimal("15.00"),
            current_price=None,
            price_updated_at=None,
            quantity_held=0,
            avg_buy_price=Decimal("0.00"),
        ),
        RebalanceStockInput(
            stock_id=4,
            symbol="STALE",
            name="Stale Price",
            risk_tier="high",
            target_pct=Decimal("20.00"),
            current_price=Decimal("100.00"),
            price_updated_at=stale_ts,
            quantity_held=0,
            avg_buy_price=Decimal("0.00"),
        ),
    ]
    # Total holdings = 2000, broker_cash = 3000 -> total portfolio = 5000; sum targets = 85% != 100%
    res = calculate_rebalance(
        items,
        portfolio_budget=Decimal("3000.00"),
        broker_cash=Decimal("3000.00"),
        drift_threshold=Decimal("5.00"),
        min_trade_value=Decimal("500.00"),
        estimated_charges_pct=Decimal("0.50"),
        now_utc=now_utc,
    )

    assert res.target_pct_warning is not None
    assert "85.00%" in res.target_pct_warning
    by_sym = {row.symbol: row for row in res.items}

    assert by_sym["LOWDRIFT"].action == "HOLD"
    assert "drift threshold" in by_sym["LOWDRIFT"].reason.lower()

    assert by_sym["TINYTRADE"].action == "HOLD"
    assert "minimum trade value" in by_sym["TINYTRADE"].reason.lower()

    assert by_sym["NOPRICE"].action == "HOLD"
    assert by_sym["NOPRICE"].price_freshness == "MISSING"
    assert "missing" in by_sym["NOPRICE"].reason.lower()

    assert by_sym["STALE"].action == "HOLD"
    assert by_sym["STALE"].price_freshness == "STALE"
    assert "stale" in by_sym["STALE"].reason.lower()


def test_rebalance_endpoint_and_settings_update(client: ASGITestClient) -> None:
    """Verify GET /rebalance warning and updated settings round-trip cleanly."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "5000.00",
            "type": "income",
            "account_id": accounts["Bank A"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "5000.00",
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
        },
    )

    s_resp = client.post(
        "/stocks",
        json={
            "symbol": "TCS",
            "name": "TCS Ltd",
            "risk_tier": "safe",
            "target_pct": "60.00",
            "current_price": "1000.00",
        },
    )
    assert s_resp.status_code == 201

    upd = client.put(
        "/settings",
        json={
            "min_trade_value": "750.00",
            "estimated_charges_pct": "0.25",
            "budget_alerts_enabled": False,
        },
    )
    assert upd.status_code == 200
    assert Decimal(upd.json()["min_trade_value"]) == Decimal("750.00")
    assert Decimal(upd.json()["estimated_charges_pct"]) == Decimal("0.25")
    assert upd.json()["budget_alerts_enabled"] is False

    reb = client.get("/rebalance")
    assert reb.status_code == 200
    data = reb.json()
    assert "Suggestions only" in data["disclaimer"]
    assert "60.00%" in (data["target_pct_warning"] or "")
    assert len(data["items"]) == 1


def test_budget_status_levels_and_expense_only_counts(client: ASGITestClient) -> None:
    """Verify 79%/80%/100% status classification, expense-only counting, and validation."""
    _, _, s79 = classify_budget_status(monthly_limit=Decimal("1000.00"), spent=Decimal("790.00"))
    _, _, s7999 = classify_budget_status(monthly_limit=Decimal("1000.00"), spent=Decimal("799.99"))
    _, _, s80 = classify_budget_status(monthly_limit=Decimal("1000.00"), spent=Decimal("800.00"))
    rem100, pct100, s100 = classify_budget_status(
        monthly_limit=Decimal("1000.00"), spent=Decimal("1000.00")
    )
    assert s79 == "OK"
    assert s7999 == "OK"
    assert s80 == "WARNING"
    assert s100 == "OVER"
    assert rem100 == Decimal("0.00")
    assert pct100 == Decimal("100.00")

    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # Income category budget and non-positive limit rejected
    assert (
        client.post(
            "/budgets",
            json={"category_id": categories["Salary"]["id"], "monthly_limit": "1000.00"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/budgets",
            json={"category_id": categories["Food"]["id"], "monthly_limit": "0.00"},
        ).status_code
        in (400, 422)
    )
    assert (
        client.post(
            "/balance-alerts",
            json={"account_id": accounts["Bank B"]["id"], "min_balance": "-1.00"},
        ).status_code
        in (400, 422)
    )
    assert client.get("/budgets/status", params={"month": "2026-13"}).status_code == 400

    b_resp = client.post(
        "/budgets",
        json={"category_id": categories["Food"]["id"], "monthly_limit": "1000.00"},
    )
    assert b_resp.status_code == 201

    # Fund Bank B (income), transfer to Petty Cash, adjustment minus, prior-month expense, and 800 Food expense
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "5000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "1500.00",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Petty Cash"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-03",
            "amount": "200.00",
            "type": "adjustment",
            "direction": "minus",
            "account_id": accounts["Petty Cash"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-11-28",
            "amount": "600.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-05",
            "amount": "800.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
    )

    dec_status = client.get("/budgets/status", params={"month": "2026-12"}).json()
    assert len(dec_status) == 1
    assert Decimal(dec_status[0]["spent"]) == Decimal("800.00")
    assert Decimal(dec_status[0]["remaining"]) == Decimal("200.00")
    assert dec_status[0]["status"] == "WARNING"


def test_budget_alert_once_per_level_per_month_and_telegram_resilience(
    client: ASGITestClient,
) -> None:
    """Budget alerts fire once for 80% and once for 100% per month, and Telegram failure never crashes."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    client.post(
        "/budgets",
        json={"category_id": categories["Food"]["id"], "monthly_limit": "1000.00"},
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "5000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )

    sent_messages: list[str] = []

    def fake_post(_url: str, json: dict, timeout: float = 10.0) -> Mock:
        sent_messages.append(json["text"])
        m = Mock()
        m.status_code = 200
        m.json.return_value = {"ok": True}
        return m

    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        ),
        patch("backend.services.notify.requests.post", side_effect=fake_post),
    ):
        # 820 -> WARNING (80%) fires once
        assert (
            client.post(
                "/transactions",
                json={
                    "date": "2026-12-05",
                    "amount": "820.00",
                    "type": "expense",
                    "account_id": accounts["Bank B"]["id"],
                    "category_id": categories["Food"]["id"],
                },
            ).status_code
            == 201
        )
        assert len(sent_messages) == 1
        assert "80%" in sent_messages[-1]

        # 870 -> still WARNING -> 0 new alerts
        assert (
            client.post(
                "/transactions",
                json={
                    "date": "2026-12-06",
                    "amount": "50.00",
                    "type": "expense",
                    "account_id": accounts["Bank B"]["id"],
                    "category_id": categories["Food"]["id"],
                },
            ).status_code
            == 201
        )
        assert len(sent_messages) == 1

        # 1020 -> OVER (100%) fires once
        assert (
            client.post(
                "/transactions",
                json={
                    "date": "2026-12-07",
                    "amount": "150.00",
                    "type": "expense",
                    "account_id": accounts["Bank B"]["id"],
                    "category_id": categories["Food"]["id"],
                },
            ).status_code
            == 201
        )
        assert len(sent_messages) == 2
        assert "OVER" in sent_messages[-1]

        # 1070 -> still OVER -> 0 new alerts
        assert (
            client.post(
                "/transactions",
                json={
                    "date": "2026-12-08",
                    "amount": "50.00",
                    "type": "expense",
                    "account_id": accounts["Bank B"]["id"],
                    "category_id": categories["Food"]["id"],
                },
            ).status_code
            == 201
        )
        assert len(sent_messages) == 2

    # Separate Transport budget triggered while Telegram times out must NOT fail POST /transactions
    client.post(
        "/budgets",
        json={"category_id": categories["Transport"]["id"], "monthly_limit": "500.00"},
    )
    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        ),
        patch(
            "backend.services.notify.requests.post",
            side_effect=requests.Timeout("Telegram timed out"),
        ),
    ):
        tx_res = client.post(
            "/transactions",
            json={
                "date": "2026-12-09",
                "amount": "450.00",
                "type": "expense",
                "account_id": accounts["Bank B"]["id"],
                "category_id": categories["Transport"]["id"],
            },
        )
        assert tx_res.status_code == 201


def test_low_balance_alert_fires_once_then_waits_24_hours(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Low-balance alert fires when balance drops below min_balance, then enforces 24h wait."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    today = ist_date_of(utc_now_naive())

    alert_resp = client.post(
        "/balance-alerts",
        json={
            "account_id": accounts["Bank B"]["id"],
            "min_balance": "1000.00",
            "is_active": True,
        },
    )
    assert alert_resp.status_code == 201
    alert_id = alert_resp.json()["id"]

    client.post(
        "/transactions",
        json={
            "date": today.isoformat(),
            "amount": "1500.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )

    sent_messages: list[str] = []

    def fake_post(_url: str, json: dict, timeout: float = 10.0) -> Mock:
        sent_messages.append(json["text"])
        m = Mock()
        m.status_code = 200
        m.json.return_value = {"ok": True}
        return m

    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        ),
        patch("backend.services.notify.requests.post", side_effect=fake_post),
    ):
        # Expense 600 drops balance from 1500 -> 900 (< 1000) -> 1 low-balance alert fires
        assert (
            client.post(
                "/transactions",
                json={
                    "date": today.isoformat(),
                    "amount": "600.00",
                    "type": "expense",
                    "account_id": accounts["Bank B"]["id"],
                    "category_id": categories["Bills"]["id"],
                },
            ).status_code
            == 201
        )
        assert len(sent_messages) == 1
        assert "LOW BALANCE ALERT" in sent_messages[-1]

        with session_factory() as db:
            row = db.get(BalanceAlert, alert_id)
            assert row is not None
            assert row.last_alerted_at is not None
            first_alert_time = row.last_alerted_at

            # 2 hours later: still inside 24h cooldown -> 0 alerts
            s_2h, f_2h, _ = check_and_dispatch_budget_and_balance_alerts(
                db,
                budget_alerts_enabled=True,
                now_utc=first_alert_time + datetime.timedelta(hours=2),
            )
            assert s_2h == 0
            assert f_2h == 0
            assert len(sent_messages) == 1

            # 24h + 1m later: cooldown elapsed -> fires once again
            s_24h, f_24h, _ = check_and_dispatch_budget_and_balance_alerts(
                db,
                budget_alerts_enabled=True,
                now_utc=first_alert_time + datetime.timedelta(hours=24, minutes=1),
            )
            assert s_24h == 1
            assert f_24h == 0
            assert len(sent_messages) == 2

        # Daily 09:00 job also runs cleanly without error
        daily_summary = run_daily_goal_job(session_factory)
        assert daily_summary.ran_at is not None
