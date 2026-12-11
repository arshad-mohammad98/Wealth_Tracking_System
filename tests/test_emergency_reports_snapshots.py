"""Phase 4B (Part 2) tests: emergency fund, net worth snapshots, monthly reports, and CSV/XLSX exports."""

import csv
import datetime
from decimal import Decimal
import io
import re
from unittest.mock import patch

from openpyxl import load_workbook
from sqlalchemy.orm import Session, sessionmaker

from backend.models import NetWorthSnapshot
from backend.scheduler import run_daily_goal_job
from backend.services.emergency import (
    calculate_average_monthly_expense,
    compute_emergency_fund_metrics,
)
from backend.services.reports import capture_daily_net_worth_snapshot
from backend.time_utils import IST, UTC, ist_date_of, utc_now_naive
from tests.conftest import ASGITestClient


def _ist_to_utc_naive(
    year: int, month: int, day: int, hour: int = 9, minute: int = 0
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


def _add_tx(
    client: ASGITestClient,
    *,
    tx_date: str,
    amount: str,
    tx_type: str,
    account_id: int,
    to_account_id: int | None = None,
    category_id: int | None = None,
    note: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "date": tx_date,
        "amount": amount,
        "type": tx_type,
        "account_id": account_id,
    }
    if to_account_id is not None:
        payload["to_account_id"] = to_account_id
    if category_id is not None:
        payload["category_id"] = category_id
    if note is not None:
        payload["note"] = note
    resp = client.post("/transactions", json=payload)
    assert resp.status_code == 201
    return resp.json()


def test_emergency_fund_math_with_fixed_data() -> None:
    """Average monthly expense (full & scaled shorter history), target, months covered, and shortfall are exact."""
    today = datetime.date(2026, 12, 11)

    # Full 90-day lookback (earliest expense <= lookback_start): 30000 / 3 = 10000.00
    full_avg = calculate_average_monthly_expense(
        [
            (today - datetime.timedelta(days=89), Decimal("10000.00")),
            (today - datetime.timedelta(days=45), Decimal("10000.00")),
            (today - datetime.timedelta(days=5), Decimal("10000.00")),
        ],
        lookback_months=3,
        today=today,
    )
    assert full_avg == Decimal("10000.00")

    # Shorter 15-day expense history scaled to 30 days: 5000 / (15/30) = 10000.00
    short_avg = calculate_average_monthly_expense(
        [
            (today - datetime.timedelta(days=14), Decimal("2000.00")),
            (today - datetime.timedelta(days=2), Decimal("3000.00")),
        ],
        lookback_months=3,
        today=today,
    )
    assert short_avg == Decimal("10000.00")

    metrics = compute_emergency_fund_metrics(
        target_months=6,
        lookback_months=3,
        account_ids=[3],
        account_names=["Bank C"],
        current_amount=Decimal("25000.00"),
        calculated_avg_monthly=full_avg,
        manual_monthly_expense=None,
    )
    assert metrics.has_enough_data is True
    assert metrics.avg_monthly_expense == Decimal("10000.00")
    assert metrics.target_amount == Decimal("60000.00")
    assert metrics.current_amount == Decimal("25000.00")
    assert metrics.shortfall == Decimal("35000.00")
    assert metrics.months_covered == Decimal("2.50")
    assert metrics.progress_pct == Decimal("41.67")
    assert metrics.status == "Low"

    # Over-funded clamps shortfall to 0.00 and progress to 100.00%
    over = compute_emergency_fund_metrics(
        target_months=6,
        lookback_months=3,
        account_ids=[3],
        account_names=["Bank C"],
        current_amount=Decimal("75000.00"),
        calculated_avg_monthly=full_avg,
        manual_monthly_expense=None,
    )
    assert over.shortfall == Decimal("0.00")
    assert over.months_covered == Decimal("7.50")
    assert over.progress_pct == Decimal("100.00")
    assert over.status == "Safe"


def test_emergency_fund_not_enough_data_and_manual_override(client: ASGITestClient) -> None:
    """Zero expense history returns 'not enough data', and manual override unlocks metrics & Goal creation."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    today = ist_date_of(utc_now_naive()).isoformat()

    _add_tx(
        client,
        tx_date=today,
        amount="12000.00",
        tx_type="income",
        account_id=accounts["Bank C"]["id"],
        category_id=categories["Salary"]["id"],
    )
    _add_tx(
        client,
        tx_date=today,
        amount="4000.00",
        tx_type="income",
        account_id=accounts["Cash Reserve"]["id"],
        category_id=categories["Other Income"]["id"],
    )

    empty_ef = client.get("/emergency-fund")
    assert empty_ef.status_code == 200
    ef_json = empty_ef.json()
    assert ef_json["has_enough_data"] is False
    assert ef_json["message"] == "not enough data"
    assert ef_json["status"] == "not enough data"
    assert ef_json["target_amount"] is None
    assert Decimal(ef_json["current_amount"]) == Decimal("12000.00")

    # Cannot create emergency goal before data/override exists
    assert client.post("/emergency-fund/create-goal").status_code == 400

    # Set manual monthly expense override & count Bank C + Cash Reserve
    upd = client.put(
        "/emergency-fund/settings",
        json={
            "target_months": 6,
            "lookback_months": 3,
            "account_ids": [accounts["Bank C"]["id"], accounts["Cash Reserve"]["id"]],
            "manual_monthly_expense": "8000.00",
        },
    )
    assert upd.status_code == 200

    ef_after = client.get("/emergency-fund").json()
    assert ef_after["has_enough_data"] is True
    assert ef_after["expense_source"] == "manual_override"
    assert Decimal(ef_after["target_amount"]) == Decimal("48000.00")
    assert Decimal(ef_after["current_amount"]) == Decimal("16000.00")
    assert Decimal(ef_after["shortfall"]) == Decimal("32000.00")
    assert Decimal(ef_after["months_covered"]) == Decimal("2.00")
    assert ef_after["status"] == "Low"

    # Optional create-goal creates a Goal on Bank C with calculated target_amount
    goal_resp = client.post("/emergency-fund/create-goal")
    assert goal_resp.status_code == 201
    goal_data = goal_resp.json()
    assert goal_data["account_id"] == accounts["Bank C"]["id"]
    assert Decimal(goal_data["target_amount"]) == Decimal("48000.00")


def test_emergency_fund_status_thresholds() -> None:
    """Verify Safe (>= target), Building (>= 50%), and Low (< 50%) thresholds."""
    avg = Decimal("10000.00")  # target for 6m = 60000.00

    safe_exact = compute_emergency_fund_metrics(
        target_months=6,
        lookback_months=3,
        account_ids=[3],
        account_names=["Bank C"],
        current_amount=Decimal("60000.00"),
        calculated_avg_monthly=avg,
        manual_monthly_expense=None,
    )
    assert safe_exact.status == "Safe"

    building_exact = compute_emergency_fund_metrics(
        target_months=6,
        lookback_months=3,
        account_ids=[3],
        account_names=["Bank C"],
        current_amount=Decimal("30000.00"),
        calculated_avg_monthly=avg,
        manual_monthly_expense=None,
    )
    assert building_exact.status == "Building"

    low_just_below = compute_emergency_fund_metrics(
        target_months=6,
        lookback_months=3,
        account_ids=[3],
        account_names=["Bank C"],
        current_amount=Decimal("29999.99"),
        calculated_avg_monthly=avg,
        manual_monthly_expense=None,
    )
    assert low_just_below.status == "Low"


def test_net_worth_snapshot_idempotent_and_no_double_count(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Snapshot is idempotent per IST date and never double-counts Broker Account balance."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    today = ist_date_of(utc_now_naive())
    today_str = today.isoformat()

    _add_tx(
        client,
        tx_date=today_str,
        amount="10000.00",
        tx_type="income",
        account_id=accounts["Bank A"]["id"],
        category_id=categories["Salary"]["id"],
    )
    _add_tx(
        client,
        tx_date=today_str,
        amount="5000.00",
        tx_type="income",
        account_id=accounts["Bank C"]["id"],
        category_id=categories["Salary"]["id"],
    )
    _add_tx(
        client,
        tx_date=today_str,
        amount="2000.00",
        tx_type="income",
        account_id=accounts["Cash Reserve"]["id"],
        category_id=categories["Other Income"]["id"],
    )
    _add_tx(
        client,
        tx_date=today_str,
        amount="4000.00",
        tx_type="transfer",
        account_id=accounts["Bank A"]["id"],
        to_account_id=accounts["Broker Account"]["id"],
    )

    s_resp = client.post(
        "/stocks",
        json={
            "symbol": "INFY",
            "name": "Infosys",
            "risk_tier": "safe",
            "target_pct": "100.00",
            "current_price": "1000.00",
        },
    )
    assert s_resp.status_code == 201
    stock_id = s_resp.json()["id"]

    t_resp = client.post(
        "/stock-trades",
        json={
            "stock_id": stock_id,
            "side": "buy",
            "trade_date": today_str,
            "quantity": 2,
            "price": "1000.00",
            "charges": "0.00",
        },
    )
    assert t_resp.status_code == 201

    # Total Net Worth = Bank (6000 + 5000 = 11000) + Cash (2000) + Broker Cash (2000) + Holdings (2000) = 17000.00
    snap_res = client.post("/snapshots/run")
    assert snap_res.status_code == 200
    snap = snap_res.json()
    assert Decimal(snap["bank_total"]) == Decimal("11000.00")
    assert Decimal(snap["cash_total"]) == Decimal("2000.00")
    assert Decimal(snap["broker_cash"]) == Decimal("2000.00")
    assert Decimal(snap["holdings_value"]) == Decimal("2000.00")
    assert Decimal(snap["total"]) == Decimal("17000.00")

    # Running daily job & manual snapshot again on the same date updates the single row idempotently
    with session_factory() as db:
        capture_daily_net_worth_snapshot(db)
        rows = db.query(NetWorthSnapshot).all()
        assert len(rows) == 1

    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
        daily_job = run_daily_goal_job(session_factory)
        assert daily_job.ran_at is not None

    history = client.get("/reports/net-worth").json()
    assert len(history) == 1
    assert Decimal(history[0]["total"]) == Decimal("17000.00")


def test_monthly_report_totals_savings_rate_and_zero_income(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Monthly report totals, MoM comparison, top 5 expenses, and zero-income savings rate work cleanly."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    # Seed November 2026: income 10000, expense 4000 -> net 6000
    _add_tx(
        client,
        tx_date="2026-11-05",
        amount="10000.00",
        tx_type="income",
        account_id=accounts["Bank B"]["id"],
        category_id=categories["Salary"]["id"],
    )
    _add_tx(
        client,
        tx_date="2026-11-10",
        amount="4000.00",
        tx_type="expense",
        account_id=accounts["Bank B"]["id"],
        category_id=categories["Food"]["id"],
    )

    # October 2026: ZERO income, 500 expense -> zero-income month must not divide by zero
    _add_tx(
        client,
        tx_date="2026-10-15",
        amount="500.00",
        tx_type="expense",
        account_id=accounts["Bank B"]["id"],
        category_id=categories["Transport"]["id"],
    )

    # December 2026: income 15000, 6 expenses totaling 6000 (so top 5 excludes smallest 100.00)
    _add_tx(
        client,
        tx_date="2026-12-01",
        amount="15000.00",
        tx_type="income",
        account_id=accounts["Bank B"]["id"],
        category_id=categories["Salary"]["id"],
    )
    for idx, (amt, cat_name) in enumerate(
        [
            ("2500.00", "Bills"),
            ("1500.00", "Food"),
            ("900.00", "Shopping"),
            ("600.00", "Health"),
            ("400.00", "Transport"),
            ("100.00", "Other"),
        ],
        start=2,
    ):
        _add_tx(
            client,
            tx_date=f"2026-12-{idx:02d}",
            amount=amt,
            tx_type="expense",
            account_id=accounts["Bank B"]["id"],
            category_id=categories[cat_name]["id"],
            note=f"Item {idx}",
        )

    # Zero-income October check
    oct_rep = client.get("/reports/monthly", params={"month": "2026-10"})
    assert oct_rep.status_code == 200
    oct_data = oct_rep.json()
    assert Decimal(oct_data["total_income"]) == Decimal("0.00")
    assert Decimal(oct_data["total_expense"]) == Decimal("500.00")
    assert Decimal(oct_data["net_saving"]) == Decimal("-500.00")
    assert Decimal(oct_data["savings_rate_pct"]) == Decimal("0.00")
    assert oct_data["savings_rate_note"] is not None

    # Capture a snapshot in December
    with session_factory() as db:
        capture_daily_net_worth_snapshot(db, now_utc=_ist_to_utc_naive(2026, 12, 11, 10, 0))

    dec_rep = client.get("/reports/monthly", params={"month": "2026-12"})
    assert dec_rep.status_code == 200
    dec_data = dec_rep.json()
    assert Decimal(dec_data["total_income"]) == Decimal("15000.00")
    assert Decimal(dec_data["total_expense"]) == Decimal("6000.00")
    assert Decimal(dec_data["net_saving"]) == Decimal("9000.00")
    assert Decimal(dec_data["savings_rate_pct"]) == Decimal("60.00")
    assert dec_data["comparison"]["previous_month"] == "2026-11"
    assert Decimal(dec_data["comparison"]["income"]["change_rs"]) == Decimal("5000.00")
    assert Decimal(dec_data["comparison"]["income"]["change_pct"]) == Decimal("50.00")
    assert [Decimal(e["amount"]) for e in dec_data["top_expenses"]] == [
        Decimal("2500.00"),
        Decimal("1500.00"),
        Decimal("900.00"),
        Decimal("600.00"),
        Decimal("400.00"),
    ]
    assert dec_data["net_worth"] is not None


def test_exports_csv_and_xlsx_valid_two_decimal_no_secrets(
    client: ASGITestClient,
) -> None:
    """CSV and XLSX exports return valid formats, expected sheets, 2-decimal money, and zero secrets."""
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)

    _add_tx(
        client,
        tx_date="2026-12-01",
        amount="2500.50",
        tx_type="income",
        account_id=accounts["Bank A"]["id"],
        category_id=categories["Salary"]["id"],
        note="Monthly salary",
    )
    _add_tx(
        client,
        tx_date="2026-12-02",
        amount="345.00",
        tx_type="expense",
        account_id=accounts["Bank A"]["id"],
        category_id=categories["Food"]["id"],
        note="Groceries",
    )
    client.post(
        "/budgets",
        json={"category_id": categories["Food"]["id"], "monthly_limit": "1000.00"},
    )
    client.post(
        "/stocks",
        json={
            "symbol": "ITC",
            "name": "ITC Ltd",
            "risk_tier": "safe",
            "target_pct": "100.00",
            "current_price": "450.25",
        },
    )

    secret_token = "SUPER_SECRET_BOT_TOKEN_12345"
    secret_chat = "SECRET_CHAT_98765"
    with patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": secret_token, "TELEGRAM_CHAT_ID": secret_chat},
    ):
        csv_resp = client.get(
            "/reports/export/transactions.csv",
            params={
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "account_id": accounts["Bank A"]["id"],
            },
        )
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert secret_token not in csv_resp.text
        assert secret_chat not in csv_resp.text
        assert "mysql+pymysql" not in csv_resp.text

        csv_rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert len(csv_rows) == 3  # header + 2 rows
        amounts_csv = [row[7] for row in csv_rows[1:]]
        assert "2500.50" in amounts_csv
        assert "345.00" in amounts_csv

        xlsx_resp = client.get("/reports/export/monthly.xlsx", params={"month": "2026-12"})
        assert xlsx_resp.status_code == 200
        assert (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            in xlsx_resp.headers["content-type"]
        )

        wb = load_workbook(io.BytesIO(xlsx_resp.content))
        assert wb.sheetnames == [
            "Summary",
            "Expenses by Category",
            "Transactions",
            "Portfolio",
        ]

        money_regex = re.compile(r"^-?\d+\.\d{2}$")
        sum_rows = list(wb["Summary"].iter_rows(values_only=True))
        sum_dict = {r[0]: r[1] for r in sum_rows if len(r) >= 2}
        assert sum_dict["Total Income (Rs)"] == "2500.50"
        assert sum_dict["Total Expense (Rs)"] == "345.00"
        assert sum_dict["Net Saving (Rs)"] == "2155.50"
        assert money_regex.match(str(sum_dict["Total Income (Rs)"]))

        exp_rows = list(wb["Expenses by Category"].iter_rows(values_only=True))
        assert exp_rows[1][0] == "Food"
        assert exp_rows[1][1] == "345.00"
        assert exp_rows[1][2] == "1000.00"

        tx_rows = list(wb["Transactions"].iter_rows(values_only=True))
        assert len(tx_rows) == 3
        for r in tx_rows[1:]:
            assert money_regex.match(str(r[7]))

        port_rows = list(wb["Portfolio"].iter_rows(values_only=True))
        assert port_rows[1][0] == "ITC"
        assert port_rows[1][5] == "450.25"

        # Ensure zero .env secrets leaked anywhere in any workbook sheet
        for sheetname in wb.sheetnames:
            for row in wb[sheetname].iter_rows(values_only=True):
                joined = " ".join(str(v) for v in row if v is not None)
                assert secret_token not in joined
                assert secret_chat not in joined
                assert "mysql+pymysql" not in joined
