"""Phase 1 money tracker core tests backed by TEST_DATABASE_URL (MySQL)."""

from concurrent.futures import ThreadPoolExecutor
import datetime
from decimal import Decimal
import threading

import pytest
from sqlalchemy.orm import Session, sessionmaker

from backend import services
from backend.models import Account
from backend.schemas import TransactionCreate
from backend.seed import seed_data
from tests.conftest import ASGITestClient, validate_test_database_url


def _accounts_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/accounts")
    assert resp.status_code == 200
    return {acc["name"]: acc for acc in resp.json()}


def _categories_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/categories")
    assert resp.status_code == 200
    return {cat["name"]: cat for cat in resp.json()}


def test_database_url_safety_guards() -> None:
    """Verify TEST_DATABASE_URL validation refuses unsafe or missing configurations."""
    with pytest.raises(RuntimeError, match="not set"):
        validate_test_database_url(None, "mysql+pymysql://u:p@localhost:3306/wealth")

    with pytest.raises(RuntimeError, match="_test"):
        validate_test_database_url(
            "mysql+pymysql://u:p@localhost:3306/wealth_tracking",
            "mysql+pymysql://u:p@localhost:3306/prod_db",
        )

    with pytest.raises(RuntimeError, match="separate database"):
        validate_test_database_url(
            "mysql+pymysql://u:p@localhost:3306/wealth_test",
            "mysql+pymysql://u:p@localhost:3306/wealth_test",
        )

    assert (
        validate_test_database_url(
            "mysql+pymysql://u:p@localhost:3306/wealth_tracking_test",
            "mysql+pymysql://u:p@localhost:3306/wealth_tracking",
        )
        == "mysql+pymysql://u:p@localhost:3306/wealth_tracking_test"
    )


def test_seed_data_created_once(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Startup creates the 6 buckets and 10 categories without duplicating on re-seed."""
    accounts = _accounts_by_name(client)
    assert set(accounts.keys()) == {
        "Bank A",
        "Bank B",
        "Bank C",
        "Broker Account",
        "Cash Reserve",
        "Petty Cash",
    }
    assert accounts["Bank A"]["type"] == "bank"
    assert accounts["Bank A"]["purpose"] == "Broker funding only"
    assert accounts["Broker Account"]["type"] == "broker"
    assert accounts["Cash Reserve"]["type"] == "cash"

    categories = _categories_by_name(client)
    expense_cats = {name for name, c in categories.items() if c["kind"] == "expense"}
    income_cats = {name for name, c in categories.items() if c["kind"] == "income"}
    assert expense_cats == {
        "Food",
        "Transport",
        "Bills",
        "Shopping",
        "Health",
        "Entertainment",
        "Education",
        "Other",
    }
    assert income_cats == {"Salary", "Other Income"}

    # Calling seed_data again on non-empty tables must not duplicate rows.
    with session_factory() as db:
        seed_data(db)

    assert len(_accounts_by_name(client)) == 6
    assert len(_categories_by_name(client)) == 10


def test_balance_after_income_expense_transfer_adjustment(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Balances reflect opening_balance + income - expense + transfers + signed adjustments."""
    with session_factory() as db:
        cash_reserve = db.query(Account).filter(Account.name == "Cash Reserve").one()
        cash_reserve.opening_balance = Decimal("1000.00")
        db.commit()

    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # 1. Income into Bank B: +5000.00
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "5000.00",
                "type": "income",
                "account_id": accounts["Bank B"]["id"],
                "category_id": categories["Salary"]["id"],
                "note": "December salary",
            },
        ).status_code
        == 201
    )

    # 2. Expense from Bank B: -1250.50 -> Bank B = 3749.50
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-02",
                "amount": "1250.50",
                "type": "expense",
                "account_id": accounts["Bank B"]["id"],
                "category_id": categories["Food"]["id"],
                "note": "Groceries",
            },
        ).status_code
        == 201
    )

    # 3. Transfer Bank B -> Bank A: 1500.00 -> Bank B = 2249.50, Bank A = 1500.00
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-03",
                "amount": "1500.00",
                "type": "transfer",
                "account_id": accounts["Bank B"]["id"],
                "to_account_id": accounts["Bank A"]["id"],
                "note": "Broker funding",
            },
        ).status_code
        == 201
    )

    # 4. Transfer Bank A -> Broker Account: 1000.00 -> Bank A = 500.00, Broker = 1000.00
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-04",
                "amount": "1000.00",
                "type": "transfer",
                "account_id": accounts["Bank A"]["id"],
                "to_account_id": accounts["Broker Account"]["id"],
            },
        ).status_code
        == 201
    )

    # 5. Positive adjustment on Petty Cash: +250.00 -> Petty Cash = 250.00
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-05",
                "amount": "250.00",
                "type": "adjustment",
                "direction": "plus",
                "account_id": accounts["Petty Cash"]["id"],
                "note": "Found cash",
            },
        ).status_code
        == 201
    )

    # 6. Negative adjustment on Cash Reserve (opening 1000.00): -150.25 -> 849.75
    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-05",
                "amount": "150.25",
                "type": "adjustment",
                "direction": "minus",
                "account_id": accounts["Cash Reserve"]["id"],
                "note": "Cash count shortage",
            },
        ).status_code
        == 201
    )

    summary_resp = client.get("/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    by_name = {acc["name"]: Decimal(acc["current_balance"]) for acc in summary["accounts"]}

    assert by_name["Bank A"] == Decimal("500.00")
    assert by_name["Bank B"] == Decimal("2249.50")
    assert by_name["Bank C"] == Decimal("0.00")
    assert by_name["Broker Account"] == Decimal("1000.00")
    assert by_name["Cash Reserve"] == Decimal("849.75")
    assert by_name["Petty Cash"] == Decimal("250.00")
    assert Decimal(summary["total_net_worth"]) == Decimal("4849.25")


def test_transfer_between_same_account_is_rejected(client: ASGITestClient) -> None:
    """Transferring from an account to itself is rejected with a clear error."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "1000.00",
            "type": "income",
            "account_id": accounts["Bank A"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )

    resp = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "200.00",
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Bank A"]["id"],
        },
    )
    assert resp.status_code == 400
    assert "different" in resp.json()["detail"].lower()


def test_overspending_is_rejected(client: ASGITestClient) -> None:
    """Expenses or outgoing transfers making a bank/cash account negative are rejected."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "300.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Other Income"]["id"],
        },
    )

    exp_resp = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "350.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
    )
    assert exp_resp.status_code == 400
    assert "insufficient balance" in exp_resp.json()["detail"].lower()

    tr_resp = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "300.01",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Bank C"]["id"],
        },
    )
    assert tr_resp.status_code == 400
    assert "insufficient balance" in tr_resp.json()["detail"].lower()

    cash_resp = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "10.00",
            "type": "expense",
            "account_id": accounts["Petty Cash"]["id"],
            "category_id": categories["Food"]["id"],
        },
    )
    assert cash_resp.status_code == 400
    assert "insufficient balance" in cash_resp.json()["detail"].lower()

    updated = _accounts_by_name(client)
    assert Decimal(updated["Bank B"]["current_balance"]) == Decimal("300.00")
    assert Decimal(updated["Bank C"]["current_balance"]) == Decimal("0.00")
    assert Decimal(updated["Petty Cash"]["current_balance"]) == Decimal("0.00")


def test_concurrent_requests_cannot_overspend_account(
    session_factory: sessionmaker[Session],
    client: ASGITestClient,
) -> None:
    """Two simultaneous requests cannot both spend the same funds from an account."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "500.00",
                "type": "income",
                "account_id": accounts["Bank B"]["id"],
                "category_id": categories["Salary"]["id"],
            },
        ).status_code
        == 201
    )

    barrier = threading.Barrier(2)

    def attempt_spend() -> str:
        payload = TransactionCreate(
            date=datetime.date(2026, 12, 2),
            amount=Decimal("400.00"),
            type="expense",
            account_id=accounts["Bank B"]["id"],
            category_id=categories["Food"]["id"],
        )
        with session_factory() as db:
            barrier.wait(timeout=5.0)
            try:
                services.create_transaction(db, payload)
                return "ok"
            except services.ValidationError:
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt_spend(), range(2)))

    assert sorted(results) == ["ok", "rejected"]
    assert Decimal(_accounts_by_name(client)["Bank B"]["current_balance"]) == Decimal("100.00")


def test_expense_on_broker_account_is_rejected(client: ASGITestClient) -> None:
    """Expenses on Broker Account are rejected even when it holds funds."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "1000.00",
            "type": "income",
            "account_id": accounts["Bank A"]["id"],
            "category_id": categories["Salary"]["id"],
        },
    )
    client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "1000.00",
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
        },
    )

    resp = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "50.00",
            "type": "expense",
            "account_id": accounts["Broker Account"]["id"],
            "category_id": categories["Other"]["id"],
        },
    )
    assert resp.status_code == 400
    assert "broker account" in resp.json()["detail"].lower()


def test_validation_rules_for_amount_destination_and_category(client: ASGITestClient) -> None:
    """Validate amount > 0, destination rules, adjustment direction, and category kind."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "0",
                "type": "income",
                "account_id": accounts["Bank B"]["id"],
            },
        ).status_code
        == 422
    )

    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "100.00",
                "type": "income",
                "account_id": accounts["Bank B"]["id"],
                "to_account_id": accounts["Bank C"]["id"],
            },
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "100.00",
                "type": "transfer",
                "account_id": accounts["Bank B"]["id"],
            },
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/transactions",
            json={
                "date": "2026-12-01",
                "amount": "100.00",
                "type": "income",
                "account_id": accounts["Bank B"]["id"],
                "category_id": categories["Food"]["id"],
            },
        ).status_code
        == 400
    )


def test_period_report_totals_are_correct(client: ASGITestClient) -> None:
    """Period report computes income, expense, net, and category breakdown within date range."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    entries = [
        {
            "date": "2026-11-25",
            "amount": "10000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
        },
        {
            "date": "2026-11-28",
            "amount": "500.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
        {
            "date": "2026-12-01",
            "amount": "4000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
        },
        {
            "date": "2026-12-03",
            "amount": "350.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
        {
            "date": "2026-12-05",
            "amount": "150.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
        {
            "date": "2026-12-06",
            "amount": "200.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Transport"]["id"],
        },
        {
            "date": "2026-12-07",
            "amount": "1000.00",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Bank C"]["id"],
        },
        {
            "date": "2026-12-08",
            "amount": "75.00",
            "type": "adjustment",
            "direction": "plus",
            "account_id": accounts["Petty Cash"]["id"],
        },
    ]
    for entry in entries:
        assert client.post("/transactions", json=entry).status_code == 201

    report_resp = client.get(
        "/report/period",
        params={"start_date": "2026-12-01", "end_date": "2026-12-10"},
    )
    assert report_resp.status_code == 200
    report = report_resp.json()

    assert Decimal(report["total_income"]) == Decimal("4000.00")
    assert Decimal(report["total_expense"]) == Decimal("700.00")
    assert Decimal(report["net"]) == Decimal("3300.00")

    breakdown = {item["category_name"]: Decimal(item["total"]) for item in report["expense_by_category"]}
    assert breakdown == {
        "Food": Decimal("500.00"),
        "Transport": Decimal("200.00"),
    }


def test_list_transactions_filters_order_and_delete(client: ASGITestClient) -> None:
    """GET /transactions returns newest first with filters, and DELETE checks balances."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    t1 = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "2000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
            "note": "First",
        },
    ).json()
    t2 = client.post(
        "/transactions",
        json={
            "date": "2026-12-05",
            "amount": "400.00",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
            "note": "Second",
        },
    ).json()
    t3 = client.post(
        "/transactions",
        json={
            "date": "2026-12-05",
            "amount": "600.00",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Bank A"]["id"],
            "note": "Third",
        },
    ).json()

    all_resp = client.get("/transactions")
    assert all_resp.status_code == 200
    assert [item["id"] for item in all_resp.json()] == [t3["id"], t2["id"], t1["id"]]

    bank_a_resp = client.get("/transactions", params={"account_id": accounts["Bank A"]["id"]})
    assert [item["id"] for item in bank_a_resp.json()] == [t3["id"]]

    food_resp = client.get(
        "/transactions",
        params={"type": "expense", "category_id": categories["Food"]["id"]},
    )
    assert [item["id"] for item in food_resp.json()] == [t2["id"]]

    # Deleting t1 (2000 income) while 1000 has already left Bank B would make Bank B -1000.00.
    reject_del = client.delete(f"/transactions/{t1['id']}")
    assert reject_del.status_code == 400
    assert "negative" in reject_del.json()["detail"].lower()

    # Delete t2 (expense) succeeds and restores 400.00 to Bank B.
    del_resp = client.delete(f"/transactions/{t2['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "id": t2["id"]}
    assert Decimal(_accounts_by_name(client)["Bank B"]["current_balance"]) == Decimal("1400.00")

    # Deleting missing ID returns 404.
    assert client.delete(f"/transactions/{t2['id']}").status_code == 404
