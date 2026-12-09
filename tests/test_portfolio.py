"""Phase 2 portfolio manager tests backed by TEST_DATABASE_URL (MySQL)."""

from concurrent.futures import ThreadPoolExecutor
import datetime
from decimal import Decimal
import threading

from sqlalchemy.orm import Session, sessionmaker

from backend import portfolio_services, services
from backend.schemas import StockTradeCreate
from tests.conftest import ASGITestClient


def _accounts_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/accounts")
    assert resp.status_code == 200
    return {acc["name"]: acc for acc in resp.json()}


def _categories_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/categories")
    assert resp.status_code == 200
    return {cat["name"]: cat for cat in resp.json()}


def _fund_broker(client: ASGITestClient, amount: str) -> None:
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": amount,
                "type": "income",
                "account_id": accounts["Bank A"]["id"],
                "category_id": categories["Salary"]["id"],
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": amount,
                "type": "transfer",
                "account_id": accounts["Bank A"]["id"],
                "to_account_id": accounts["Broker Account"]["id"],
            },
        ).status_code
        == 201
    )


def _create_stock(
    client: ASGITestClient,
    *,
    symbol: str,
    name: str,
    risk_tier: str,
    target_pct: str,
    current_price: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "symbol": symbol,
        "name": name,
        "risk_tier": risk_tier,
        "target_pct": target_pct,
    }
    if current_price is not None:
        payload["current_price"] = current_price
    resp = client.post("/stocks", json=payload)
    assert resp.status_code == 201
    return resp.json()


def test_average_price_after_two_buys_and_unchanged_after_sell(client: ASGITestClient) -> None:
    """Average buy price updates across buys and remains unchanged after a partial sell."""
    _fund_broker(client, "5000.00")
    tcs = _create_stock(
        client,
        symbol="tcs",
        name="Tata Consultancy Services",
        risk_tier="safe",
        target_pct="100.00",
    )
    assert tcs["symbol"] == "TCS"
    assert tcs["warning"] is None

    # Buy 1: 2 shares @ 100.00 (charges 0) -> cost 200.00
    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": tcs["id"],
                "side": "buy",
                "trade_date": "2026-12-02",
                "quantity": 2,
                "price": "100.00",
                "charges": "0.00",
            },
        ).status_code
        == 201
    )

    # Buy 2: 2 shares @ 150.00 (charges 20.00) -> cost 320.00 -> total cost 520.00 / 4 = 130.00
    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": tcs["id"],
                "side": "buy",
                "trade_date": "2026-12-03",
                "quantity": 2,
                "price": "150.00",
                "charges": "20.00",
            },
        ).status_code
        == 201
    )

    portfolio = client.get("/portfolio").json()
    item = portfolio["items"][0]
    assert item["quantity_held"] == 4
    assert Decimal(item["average_buy_price"]) == Decimal("130.00")
    assert Decimal(item["invested_amount"]) == Decimal("520.00")
    assert Decimal(portfolio["broker_cash"]) == Decimal("4480.00")

    # Sell 1 share @ 200.00 (charges 10.00)
    # Realized P/L = (200 - 130) * 1 - 10 = 60.00; avg price remains 130.00
    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": tcs["id"],
                "side": "sell",
                "trade_date": "2026-12-04",
                "quantity": 1,
                "price": "200.00",
                "charges": "10.00",
            },
        ).status_code
        == 201
    )

    portfolio_after_sell = client.get("/portfolio").json()
    item_after = portfolio_after_sell["items"][0]
    assert item_after["quantity_held"] == 3
    assert Decimal(item_after["average_buy_price"]) == Decimal("130.00")
    assert Decimal(item_after["invested_amount"]) == Decimal("390.00")
    assert Decimal(item_after["realized_pl"]) == Decimal("60.00")
    # Broker cash = 4480.00 + (200.00 - 10.00) = 4670.00
    assert Decimal(portfolio_after_sell["broker_cash"]) == Decimal("4670.00")


def test_selling_more_than_held_is_rejected(client: ASGITestClient) -> None:
    """Selling more shares than held or invalid fractional/zero quantities are rejected."""
    _fund_broker(client, "2000.00")
    infy = _create_stock(
        client,
        symbol="INFY",
        name="Infosys",
        risk_tier="safe",
        target_pct="100.00",
    )

    assert (
        client.post(
            "/stock-trades",
            json={
                "stock_id": infy["id"],
                "side": "buy",
                "trade_date": "2026-12-02",
                "quantity": 3,
                "price": "100.00",
            },
        ).status_code
        == 201
    )

    # Selling 4 when only 3 held
    sell_resp = client.post(
        "/stock-trades",
        json={
            "stock_id": infy["id"],
            "side": "sell",
            "trade_date": "2026-12-03",
            "quantity": 4,
            "price": "110.00",
        },
    )
    assert sell_resp.status_code == 400
    assert "only 3 held" in sell_resp.json()["detail"].lower()

    # Non-whole quantity rejected
    frac_resp = client.post(
        "/stock-trades",
        json={
            "stock_id": infy["id"],
            "side": "buy",
            "trade_date": "2026-12-03",
            "quantity": 1.5,
            "price": "100.00",
        },
    )
    assert frac_resp.status_code == 422

    # Quantity 0 rejected
    zero_resp = client.post(
        "/stock-trades",
        json={
            "stock_id": infy["id"],
            "side": "buy",
            "trade_date": "2026-12-03",
            "quantity": 0,
            "price": "100.00",
        },
    )
    assert zero_resp.status_code == 422


def test_buying_with_insufficient_broker_cash_is_rejected(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Buys exceeding broker cash (including charges) or concurrent buys are rejected."""
    _fund_broker(client, "500.00")
    itc = _create_stock(
        client,
        symbol="ITC",
        name="ITC Limited",
        risk_tier="safe",
        target_pct="100.00",
    )

    # 2 * 250.00 + 10.00 charges = 510.00 > 500.00 broker cash
    resp = client.post(
        "/stock-trades",
        json={
            "stock_id": itc["id"],
            "side": "buy",
            "trade_date": "2026-12-02",
            "quantity": 2,
            "price": "250.00",
            "charges": "10.00",
        },
    )
    assert resp.status_code == 400
    assert "insufficient broker cash" in resp.json()["detail"].lower()

    # Concurrent buys of 300.00 each against 500.00 broker cash: only one succeeds
    barrier = threading.Barrier(2)

    def try_buy() -> str:
        payload = StockTradeCreate(
            stock_id=itc["id"],
            side="buy",
            trade_date=datetime.date(2026, 12, 2),
            quantity=1,
            price=Decimal("300.00"),
            charges=Decimal("0.00"),
        )
        with session_factory() as db:
            barrier.wait(timeout=5.0)
            try:
                portfolio_services.create_stock_trade(db, payload)
                return "ok"
            except services.ValidationError:
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: try_buy(), range(2)))

    assert sorted(results) == ["ok", "rejected"]
    portfolio = client.get("/portfolio").json()
    assert Decimal(portfolio["broker_cash"]) == Decimal("200.00")
    assert portfolio["items"][0]["quantity_held"] == 1


def test_realized_and_unrealized_pl_are_correct(client: ASGITestClient) -> None:
    """Realized P/L and unrealized P/L (Rs and %) match manual prices and trade history."""
    _fund_broker(client, "5000.00")
    s1 = _create_stock(
        client,
        symbol="HDFCBANK",
        name="HDFC Bank",
        risk_tier="safe",
        target_pct="50.00",
    )
    s2 = _create_stock(
        client,
        symbol="ZOMATO",
        name="Zomato",
        risk_tier="high",
        target_pct="50.00",
    )

    # Buy 10 HDFCBANK @ 100.00, sell 4 @ 125.00 (charges 10)
    # Remaining: 6 shares @ avg 100 = 600.00 invested; Realized P/L = (125-100)*4 - 10 = 90.00
    client.post(
        "/stock-trades",
        json={
            "stock_id": s1["id"],
            "side": "buy",
            "trade_date": "2026-12-01",
            "quantity": 10,
            "price": "100.00",
        },
    )
    client.post(
        "/stock-trades",
        json={
            "stock_id": s1["id"],
            "side": "sell",
            "trade_date": "2026-12-02",
            "quantity": 4,
            "price": "125.00",
            "charges": "10.00",
        },
    )

    # Buy 5 ZOMATO @ 200.00 = 1000.00 invested
    client.post(
        "/stock-trades",
        json={
            "stock_id": s2["id"],
            "side": "buy",
            "trade_date": "2026-12-02",
            "quantity": 5,
            "price": "200.00",
        },
    )

    # Before prices are set: unrealized_pl is None, total_current_value falls back to invested
    p_no_price = client.get("/portfolio").json()
    assert p_no_price["items"][0]["unrealized_pl"] is None
    assert Decimal(p_no_price["total_invested"]) == Decimal("1600.00")
    assert Decimal(p_no_price["total_current_value"]) == Decimal("1600.00")
    assert Decimal(p_no_price["total_realized_pl"]) == Decimal("90.00")

    # Set manual prices: HDFCBANK -> 150.00 (val 900, +300 = +50%), ZOMATO -> 180.00 (val 900, -100 = -10%)
    assert (
        client.put(f"/stocks/{s1['id']}/price", json={"current_price": "150.00"}).status_code
        == 200
    )
    assert (
        client.put(f"/stocks/{s2['id']}/price", json={"current_price": "180.00"}).status_code
        == 200
    )

    p = client.get("/portfolio").json()
    by_sym = {item["symbol"]: item for item in p["items"]}

    assert Decimal(by_sym["HDFCBANK"]["current_value"]) == Decimal("900.00")
    assert Decimal(by_sym["HDFCBANK"]["unrealized_pl"]) == Decimal("300.00")
    assert Decimal(by_sym["HDFCBANK"]["unrealized_pl_pct"]) == Decimal("50.00")
    assert Decimal(by_sym["HDFCBANK"]["realized_pl"]) == Decimal("90.00")

    assert Decimal(by_sym["ZOMATO"]["current_value"]) == Decimal("900.00")
    assert Decimal(by_sym["ZOMATO"]["unrealized_pl"]) == Decimal("-100.00")
    assert Decimal(by_sym["ZOMATO"]["unrealized_pl_pct"]) == Decimal("-10.00")

    assert Decimal(p["total_invested"]) == Decimal("1600.00")
    assert Decimal(p["total_current_value"]) == Decimal("1800.00")
    assert Decimal(p["total_unrealized_pl"]) == Decimal("200.00")
    assert Decimal(p["total_unrealized_pl_pct"]) == Decimal("12.50")
    assert Decimal(p["total_realized_pl"]) == Decimal("90.00")


def test_allocation_drift_and_affordability_calculations(client: ASGITestClient) -> None:
    """Allocation targets, budget affordability, NOT AFFORDABLE flag, and drift threshold work."""
    _fund_broker(client, "5000.00")

    # Default settings: budget 3000.00, drift_threshold 5.00
    settings = client.get("/settings").json()
    assert Decimal(settings["portfolio_budget"]) == Decimal("3000.00")
    assert Decimal(settings["drift_threshold"]) == Decimal("5.00")

    # Create stocks summing to 75% first -> saves with warning (not blocked)
    s1 = _create_stock(
        client,
        symbol="SAFE1",
        name="Safe Corp",
        risk_tier="safe",
        target_pct="40.00",
        current_price="500.00",
    )
    s2 = _create_stock(
        client,
        symbol="MOD1",
        name="Moderate One",
        risk_tier="moderate",
        target_pct="35.00",
        current_price="300.00",
    )
    assert "75.00%" in s2["warning"]

    # Adjust MOD1 to 25%, add MOD2 25% and HIGH1 10% (total 100%)
    upd_mod1 = client.put(
        f"/stocks/{s2['id']}",
        json={
            "symbol": "MOD1",
            "name": "Moderate One",
            "risk_tier": "moderate",
            "target_pct": "25.00",
            "is_active": True,
        },
    ).json()
    assert "65.00%" in upd_mod1["warning"]

    s3 = _create_stock(
        client,
        symbol="MOD2",
        name="Moderate Two",
        risk_tier="moderate",
        target_pct="25.00",
        current_price="250.00",
    )
    s4 = _create_stock(
        client,
        symbol="HIGH1",
        name="High Risk Expensive",
        risk_tier="high",
        target_pct="10.00",
        current_price="450.00",  # target amount = 300.00 -> 0 shares -> NOT AFFORDABLE
    )
    assert s4["warning"] is None

    # Buy 3 shares of SAFE1 @ 500 = 1500, 1 share of MOD1 @ 300 = 300, 1 share of MOD2 @ 200 (price 250) = 250
    # Total current value = 1500 + 300 + 250 + 0 = 2050
    client.post(
        "/stock-trades",
        json={"stock_id": s1["id"], "side": "buy", "trade_date": "2026-12-01", "quantity": 3, "price": "500.00"},
    )
    client.post(
        "/stock-trades",
        json={"stock_id": s2["id"], "side": "buy", "trade_date": "2026-12-01", "quantity": 1, "price": "300.00"},
    )
    client.post(
        "/stock-trades",
        json={"stock_id": s3["id"], "side": "buy", "trade_date": "2026-12-01", "quantity": 1, "price": "200.00"},
    )

    p = client.get("/portfolio").json()
    by_sym = {item["symbol"]: item for item in p["items"]}

    # Affordability checks for Rs 3000 budget:
    # SAFE1: target 1200, price 500 -> 2 shares, cost 1000, leftover 200
    assert Decimal(by_sym["SAFE1"]["target_amount"]) == Decimal("1200.00")
    assert by_sym["SAFE1"]["shares_possible"] == 2
    assert Decimal(by_sym["SAFE1"]["affordability_cost"]) == Decimal("1000.00")
    assert Decimal(by_sym["SAFE1"]["leftover_cash"]) == Decimal("200.00")
    assert by_sym["SAFE1"]["not_affordable"] is False

    # HIGH1: target 300, price 450 -> 0 shares -> NOT AFFORDABLE
    assert Decimal(by_sym["HIGH1"]["target_amount"]) == Decimal("300.00")
    assert by_sym["HIGH1"]["shares_possible"] == 0
    assert Decimal(by_sym["HIGH1"]["affordability_cost"]) == Decimal("0.00")
    assert Decimal(by_sym["HIGH1"]["leftover_cash"]) == Decimal("300.00")
    assert by_sym["HIGH1"]["not_affordable"] is True
    assert by_sym["HIGH1"]["affordability_status"] == "NOT AFFORDABLE"

    # Actual % & Drift:
    # SAFE1: 1500 / 2050 * 100 = 73.17%, target 40.00% -> drift +33.17% -> flagged
    assert Decimal(by_sym["SAFE1"]["actual_pct"]) == Decimal("73.17")
    assert Decimal(by_sym["SAFE1"]["drift_pct"]) == Decimal("33.17")
    assert by_sym["SAFE1"]["drift_flag"] is True

    # Update settings: raise portfolio_budget to 6000 (HIGH1 target=600 >= 450 -> affordable!)
    # and raise drift_threshold to 40.00 (SAFE1 drift 33.17 <= 40.00 -> no longer flagged)
    upd_settings = client.put(
        "/settings",
        json={"portfolio_budget": "6000.00", "drift_threshold": "40.00"},
    ).json()
    assert Decimal(upd_settings["portfolio_budget"]) == Decimal("6000.00")
    assert Decimal(upd_settings["drift_threshold"]) == Decimal("40.00")

    p2 = client.get("/portfolio").json()
    by_sym2 = {item["symbol"]: item for item in p2["items"]}
    assert by_sym2["HIGH1"]["shares_possible"] == 1
    assert by_sym2["HIGH1"]["not_affordable"] is False
    assert by_sym2["SAFE1"]["drift_flag"] is False


def test_net_worth_does_not_double_count_broker_account_and_trade_delete_checks(
    client: ASGITestClient,
) -> None:
    """Net worth counts Broker cash + holdings value once without double counting Broker Account."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # Income Rs 5000 into Bank B, Rs 3000 into Bank A, transfer 3000 Bank A -> Broker Account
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
    income_a = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "3000.00",
            "type": "income",
            "account_id": accounts["Bank A"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    ).json()
    transfer_broker = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "3000.00",
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
        },
    ).json()

    # Before buying stocks: Bank B 5000 + Broker cash 3000 + Holdings 0 = 8000
    s0 = client.get("/summary").json()
    assert Decimal(s0["broker_cash"]) == Decimal("3000.00")
    assert Decimal(s0["holdings_value"]) == Decimal("0.00")
    assert Decimal(s0["total_net_worth"]) == Decimal("8000.00")

    # Buy 10 shares @ 200.00 (no current_price set yet) -> Broker cash 1000, Invested/Holdings 2000 -> Net Worth still 8000
    tcs = _create_stock(
        client,
        symbol="TCS",
        name="TCS",
        risk_tier="safe",
        target_pct="100.00",
    )
    buy_trade = client.post(
        "/stock-trades",
        json={
            "stock_id": tcs["id"],
            "side": "buy",
            "trade_date": "2026-12-02",
            "quantity": 10,
            "price": "200.00",
        },
    ).json()

    s1 = client.get("/summary").json()
    assert Decimal(s1["broker_cash"]) == Decimal("1000.00")
    assert Decimal(s1["holdings_value"]) == Decimal("2000.00")
    assert Decimal(s1["total_net_worth"]) == Decimal("8000.00")

    # Set manual price to 250.00 -> Holdings 2500 -> Net Worth = 5000 + 1000 + 2500 = 8500
    client.put(f"/stocks/{tcs['id']}/price", json={"current_price": "250.00"})
    s2 = client.get("/summary").json()
    assert Decimal(s2["broker_cash"]) == Decimal("1000.00")
    assert Decimal(s2["holdings_value"]) == Decimal("2500.00")
    assert Decimal(s2["total_net_worth"]) == Decimal("8500.00")

    # Deleting the funding transfer into Broker Account is rejected because Rs 2000 was spent on stocks
    del_transfer = client.delete(f"/transactions/{transfer_broker['id']}")
    assert del_transfer.status_code == 400
    assert "negative" in del_transfer.json()["detail"].lower()
    assert client.delete(f"/transactions/{income_a['id']}").status_code == 400

    # Sell 5 shares @ 250.00 -> Broker cash 2250, Holdings 1250
    sell_trade = client.post(
        "/stock-trades",
        json={
            "stock_id": tcs["id"],
            "side": "sell",
            "trade_date": "2026-12-03",
            "quantity": 5,
            "price": "250.00",
        },
    ).json()

    # Deleting buy_trade while sell_trade exists is rejected (held qty would become negative)
    del_buy = client.delete(f"/stock-trades/{buy_trade['id']}")
    assert del_buy.status_code == 400

    # Buy another stock using proceeds (cost 1500; broker cash drops from 2250 to 750)
    infy = _create_stock(
        client, symbol="INFY", name="Infosys", risk_tier="safe", target_pct="0.00"
    )
    client.post(
        "/stock-trades",
        json={
            "stock_id": infy["id"],
            "side": "buy",
            "trade_date": "2026-12-04",
            "quantity": 10,
            "price": "150.00",
        },
    )

    # Deleting sell_trade (1250 proceeds) while broker cash is 750 is rejected (cash would become -500)
    del_sell = client.delete(f"/stock-trades/{sell_trade['id']}")
    assert del_sell.status_code == 400
    assert "negative" in del_sell.json()["detail"].lower()

    # Trade listing filter & deletion when valid
    trades_sell = client.get("/stock-trades", params={"side": "sell"}).json()
    assert [t["id"] for t in trades_sell] == [sell_trade["id"]]
