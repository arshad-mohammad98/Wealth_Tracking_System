"""Phase 1 money tracker core tests using a temporary SQLite database."""

from decimal import Decimal

from backend.database import create_db_engine, create_session_factory, init_db
from backend.models import Account
from backend.seed import seed_data
from tests.conftest import ASGITestClient


def _accounts_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/accounts")
    assert resp.status_code == 200
    return {acc["name"]: acc for acc in resp.json()}


def _categories_by_name(client: ASGITestClient) -> dict[str, dict]:
    resp = client.get("/categories")
    assert resp.status_code == 200
    return {cat["name"]: cat for cat in resp.json()}


def test_seed_data_created_once(test_db_url: str, client: ASGITestClient) -> None:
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
    engine = create_db_engine(test_db_url)
    session_factory = create_session_factory(engine)
    with session_factory() as db:
        seed_data(db)
    engine.dispose()

    assert len(_accounts_by_name(client)) == 6
    assert len(_categories_by_name(client)) == 10


def test_balance_after_income_expense_transfer_adjustment(
    test_db_url: str,
    client: ASGITestClient,
) -> None:
    """Balances reflect opening_balance + income - expense + transfers + signed adjustments."""
    # Set an opening balance on Cash Reserve to verify opening_balance is included.
    engine = create_db_engine(test_db_url)
    session_factory = create_session_factory(engine)
    init_db(engine, session_factory)
    with session_factory() as db:
        cash_reserve = db.query(Account).filter(Account.name == "Cash Reserve").one()
        cash_reserve.opening_balance = Decimal("1000.00")
        db.commit()
    engine.dispose()

    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # 1. Income into Bank B: +5000.00
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "5000.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Salary"]["id"],
            "note": "December salary",
        },
    )
    assert r.status_code == 201

    # 2. Expense from Bank B: -1250.50 -> Bank B = 3749.50
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-02",
            "amount": "1250.50",
            "type": "expense",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
            "note": "Groceries",
        },
    )
    assert r.status_code == 201

    # 3. Transfer Bank B -> Bank A: 1500.00 -> Bank B = 2249.50, Bank A = 1500.00
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-03",
            "amount": "1500.00",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Bank A"]["id"],
            "note": "Broker funding",
        },
    )
    assert r.status_code == 201

    # 4. Transfer Bank A -> Broker Account: 1000.00 -> Bank A = 500.00, Broker = 1000.00
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-04",
            "amount": "1000.00",
            "type": "transfer",
            "account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
        },
    )
    assert r.status_code == 201

    # 5. Positive adjustment on Petty Cash: +250.00 -> Petty Cash = 250.00
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-05",
            "amount": "250.00",
            "type": "adjustment",
            "direction": "plus",
            "account_id": accounts["Petty Cash"]["id"],
            "note": "Found cash",
        },
    )
    assert r.status_code == 201

    # 6. Negative adjustment on Cash Reserve (opening 1000.00): -150.25 -> 849.75
    r = client.post(
        "/transactions",
        json={
            "date": "2026-12-05",
            "amount": "150.25",
            "type": "adjustment",
            "direction": "minus",
            "account_id": accounts["Cash Reserve"]["id"],
            "note": "Cash count shortage",
        },
    )
    assert r.status_code == 201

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

    # Expense exceeding Bank B balance (300.00)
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

    # Outgoing transfer exceeding Bank B balance (300.00)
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

    # Cash account overspend on empty Petty Cash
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

    # Confirm balances remained unchanged after rejected operations.
    updated = _accounts_by_name(client)
    assert Decimal(updated["Bank B"]["current_balance"]) == Decimal("300.00")
    assert Decimal(updated["Bank C"]["current_balance"]) == Decimal("0.00")
    assert Decimal(updated["Petty Cash"]["current_balance"]) == Decimal("0.00")


def test_expense_on_broker_account_is_rejected(client: ASGITestClient) -> None:
    """Expenses on Broker Account are rejected even when it holds funds."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # Fund Bank A -> Broker Account so Broker Account has 1000.00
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

    # Amount <= 0 rejected
    resp_zero = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "0",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
        },
    )
    assert resp_zero.status_code == 422

    # Non-transfer with to_account_id rejected
    resp_to = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "100.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Bank C"]["id"],
        },
    )
    assert resp_to.status_code == 400

    # Transfer missing to_account_id rejected
    resp_missing_to = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "100.00",
            "type": "transfer",
            "account_id": accounts["Bank B"]["id"],
        },
    )
    assert resp_missing_to.status_code == 400

    # Category kind mismatch rejected (expense category on income)
    resp_cat_mismatch = client.post(
        "/transactions",
        json={
            "date": "2026-12-01",
            "amount": "100.00",
            "type": "income",
            "account_id": accounts["Bank B"]["id"],
            "category_id": categories["Food"]["id"],
        },
    )
    assert resp_cat_mismatch.status_code == 400


def test_period_report_totals_are_correct(client: ASGITestClient) -> None:
    """Period report computes income, expense, net, and category breakdown within date range."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # Seed Bank B outside and inside target December range
    entries = [
        # Outside range (Nov)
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
        # Inside range (Dec 1 - Dec 10)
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
        # Transfers & adjustments must NOT count as income or expense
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
    """GET /transactions returns newest first with filters, and DELETE removes entries."""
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
    ids_newest_first = [item["id"] for item in all_resp.json()]
    assert ids_newest_first == [t3["id"], t2["id"], t1["id"]]

    # Filtering by Bank A includes the incoming transfer t3
    bank_a_resp = client.get("/transactions", params={"account_id": accounts["Bank A"]["id"]})
    assert [item["id"] for item in bank_a_resp.json()] == [t3["id"]]

    # Filtering by type and category
    food_resp = client.get(
        "/transactions",
        params={"type": "expense", "category_id": categories["Food"]["id"]},
    )
    assert [item["id"] for item in food_resp.json()] == [t2["id"]]

    # Delete t2 and verify Bank B balance increases by 400.00
    del_resp = client.delete(f"/transactions/{t2['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "id": t2["id"]}
    assert Decimal(_accounts_by_name(client)["Bank B"]["current_balance"]) == Decimal("1400.00")

    # Deleting missing ID returns 404
    assert client.delete(f"/transactions/{t2['id']}").status_code == 404
