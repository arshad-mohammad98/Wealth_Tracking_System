"""Phase 4A (Part 2) tests: recurring transfer reminders, occurrences, confirmations, and upcoming feed."""

import datetime
from decimal import Decimal
from unittest.mock import Mock, patch

from sqlalchemy.orm import Session, sessionmaker

from backend.models import RecurringOccurrence, Transaction
from backend.scheduler import run_daily_goal_job
from backend.services.recurring import (
    compute_due_dates_in_window,
    generate_pending_occurrences,
    run_daily_recurring_checks,
)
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


def _fund_account(
    client: ASGITestClient,
    *,
    account_name: str,
    amount: str,
    tx_date: str,
) -> None:
    accounts = _accounts_by_name(client)
    categories = _categories_by_name(client)
    resp = client.post(
        "/transactions",
        json={
            "date": tx_date,
            "amount": amount,
            "type": "income",
            "account_id": accounts[account_name]["id"],
            "category_id": categories["Salary"]["id"],
            "note": "Seed funding",
        },
    )
    assert resp.status_code == 201


def test_occurrence_generation_is_idempotent(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Daily occurrence generation for the next 35 days never creates duplicates."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())

    weekly_resp = client.post(
        "/recurring",
        json={
            "name": "Weekly Petty Topup",
            "from_account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Petty Cash"]["id"],
            "amount": "500.00",
            "frequency": "weekly",
            "weekday": today.weekday(),
            "start_date": today.isoformat(),
            "is_active": True,
        },
    )
    assert weekly_resp.status_code == 201
    weekly_id = weekly_resp.json()["id"]

    expected_dates = compute_due_dates_in_window(
        frequency="weekly",
        day_of_month=None,
        weekday=today.weekday(),
        start_date=today,
        end_date=None,
        window_start=today,
        window_end=today + datetime.timedelta(days=35),
    )

    occ_before = client.get("/recurring/occurrences").json()
    assert [o["due_date"] for o in occ_before] == [d.isoformat() for d in expected_dates]

    # Running daily generator and /jobs/daily/run multiple times must create 0 duplicates
    with session_factory() as db:
        added_1 = generate_pending_occurrences(db, today=today)
        added_2 = generate_pending_occurrences(db, today=today)
        assert added_1 == 0
        assert added_2 == 0

    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
        job_resp = client.post("/jobs/daily/run")
        assert job_resp.status_code == 200
        assert job_resp.json()["recurring_generated"] == 0

    occ_after = client.get("/recurring/occurrences").json()
    assert len(occ_after) == len(expected_dates)
    assert all(o["recurring_id"] == weekly_id for o in occ_after)


def test_mark_done_creates_exactly_one_transfer_and_updates_balances(
    client: ASGITestClient,
) -> None:
    """Confirming an occurrence creates one transfer with 'Recurring: <name>' and updates balances."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    _fund_account(client, account_name="Bank A", amount="10000.00", tx_date=today.isoformat())

    rec_resp = client.post(
        "/recurring",
        json={
            "name": "Broker Monthly Funding",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
            "amount": "3000.00",
            "frequency": "weekly",
            "weekday": today.weekday(),
            "start_date": today.isoformat(),
        },
    )
    assert rec_resp.status_code == 201

    first_occ = client.get("/recurring/occurrences", params={"status": "pending"}).json()[0]
    occ_id = first_occ["id"]

    # Confirm with an overridden amount and custom date
    done_resp = client.post(
        f"/recurring/occurrences/{occ_id}/done",
        json={"amount": "3500.00", "date": today.isoformat()},
    )
    assert done_resp.status_code == 200
    done_data = done_resp.json()
    assert done_data["status"] == "done"
    assert done_data["transaction_id"] is not None
    assert Decimal(done_data["actual_amount"]) == Decimal("3500.00")

    # Re-confirming an already done occurrence is rejected and creates no 2nd transfer
    second_try = client.post(f"/recurring/occurrences/{occ_id}/done")
    assert second_try.status_code == 400

    transfers = client.get("/transactions", params={"type": "transfer"}).json()
    assert len(transfers) == 1
    assert transfers[0]["id"] == done_data["transaction_id"]
    assert transfers[0]["note"] == "Recurring: Broker Monthly Funding"
    assert Decimal(transfers[0]["amount"]) == Decimal("3500.00")

    updated_accounts = _accounts_by_name(client)
    assert Decimal(updated_accounts["Bank A"]["current_balance"]) == Decimal("6500.00")
    assert Decimal(updated_accounts["Broker Account"]["current_balance"]) == Decimal("3500.00")


def test_mark_done_fails_cleanly_on_insufficient_balance_and_stays_pending(
    client: ASGITestClient,
) -> None:
    """Overspend validation blocks confirmation cleanly and leaves occurrence pending."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    _fund_account(client, account_name="Bank A", amount="1000.00", tx_date=today.isoformat())

    rec_resp = client.post(
        "/recurring",
        json={
            "name": "Large Broker Transfer",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
            "amount": "5000.00",
            "frequency": "weekly",
            "weekday": today.weekday(),
            "start_date": today.isoformat(),
        },
    )
    assert rec_resp.status_code == 201

    occ_id = client.get("/recurring/occurrences", params={"status": "pending"}).json()[0]["id"]
    fail_resp = client.post(f"/recurring/occurrences/{occ_id}/done")
    assert fail_resp.status_code == 400
    assert "insufficient balance" in fail_resp.json()["detail"].lower()

    # Occurrence remains pending with no transaction linked
    occs = client.get("/recurring/occurrences", params={"status": "pending"}).json()
    matching = [o for o in occs if o["id"] == occ_id]
    assert len(matching) == 1
    assert matching[0]["status"] == "pending"
    assert matching[0]["transaction_id"] is None

    assert client.get("/transactions", params={"type": "transfer"}).json() == []
    updated_accounts = _accounts_by_name(client)
    assert Decimal(updated_accounts["Bank A"]["current_balance"]) == Decimal("1000.00")


def test_skip_creates_no_transaction(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Skipping an occurrence marks it skipped, creates no transaction, and stays skipped."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())

    rec_resp = client.post(
        "/recurring",
        json={
            "name": "Reserve Transfer",
            "from_account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Cash Reserve"]["id"],
            "amount": "1500.00",
            "frequency": "weekly",
            "weekday": today.weekday(),
            "start_date": today.isoformat(),
        },
    )
    assert rec_resp.status_code == 201
    occ_id = client.get("/recurring/occurrences").json()[0]["id"]

    skip_resp = client.post(f"/recurring/occurrences/{occ_id}/skip")
    assert skip_resp.status_code == 200
    assert skip_resp.json()["status"] == "skipped"
    assert skip_resp.json()["transaction_id"] is None

    # No transactions created, and daily generation does not re-open skipped date
    assert client.get("/transactions").json() == []
    with session_factory() as db:
        assert generate_pending_occurrences(db, today=today) == 0


def test_editing_and_deleting_schedule_leaves_done_occurrences_unchanged(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Editing or deleting a recurring schedule only affects pending future occurrences, never done ones."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    _fund_account(client, account_name="Bank B", amount="10000.00", tx_date=today.isoformat())

    rec_resp = client.post(
        "/recurring",
        json={
            "name": "Weekly Vault Move",
            "from_account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Cash Reserve"]["id"],
            "amount": "1000.00",
            "frequency": "weekly",
            "weekday": today.weekday(),
            "start_date": today.isoformat(),
        },
    )
    assert rec_resp.status_code == 201
    rec_id = rec_resp.json()["id"]

    occs = client.get("/recurring/occurrences").json()
    assert len(occs) >= 2
    first_occ_id = occs[0]["id"]

    done_resp = client.post(f"/recurring/occurrences/{first_occ_id}/done")
    assert done_resp.status_code == 200
    original_tx_id = done_resp.json()["transaction_id"]
    original_due_date = done_resp.json()["due_date"]

    # Shift weekday by +2 days and change amount to 2000.00
    new_weekday = (today.weekday() + 2) % 7
    edit_resp = client.put(
        f"/recurring/{rec_id}",
        json={
            "name": "Updated Vault Move",
            "from_account_id": accounts["Bank B"]["id"],
            "to_account_id": accounts["Cash Reserve"]["id"],
            "amount": "2000.00",
            "frequency": "weekly",
            "weekday": new_weekday,
            "start_date": today.isoformat(),
            "is_active": True,
        },
    )
    assert edit_resp.status_code == 200

    done_list = client.get("/recurring/occurrences", params={"status": "done"}).json()
    assert len(done_list) == 1
    assert done_list[0]["id"] == first_occ_id
    assert done_list[0]["due_date"] == original_due_date
    assert done_list[0]["transaction_id"] == original_tx_id
    assert Decimal(done_list[0]["actual_amount"]) == Decimal("1000.00")

    pending_list = client.get("/recurring/occurrences", params={"status": "pending"}).json()
    assert len(pending_list) >= 1
    for p in pending_list:
        assert datetime.date.fromisoformat(p["due_date"]).weekday() == new_weekday
        assert Decimal(p["scheduled_amount"]) == Decimal("2000.00")

    # Deleting the schedule removes pending future occurrences while keeping done history & transaction
    del_resp = client.delete(f"/recurring/{rec_id}")
    assert del_resp.status_code == 200
    assert client.get("/recurring").json() == []
    assert client.get("/recurring/occurrences", params={"status": "pending"}).json() == []

    done_after_del = client.get("/recurring/occurrences", params={"status": "done"}).json()
    assert len(done_after_del) == 1
    assert done_after_del[0]["transaction_id"] == original_tx_id

    with session_factory() as db:
        tx_row = db.get(Transaction, original_tx_id)
        assert tx_row is not None
        occ_row = db.get(RecurringOccurrence, first_occ_id)
        assert occ_row is not None


def test_recurring_validation_rules(client: ASGITestClient) -> None:
    """From/to account difference, positive amount, and monthly day 1-28 validation are enforced."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())

    same_account = client.post(
        "/recurring",
        json={
            "name": "Same Account Transfer",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Bank A"]["id"],
            "amount": "1000.00",
            "frequency": "monthly",
            "day_of_month": 5,
            "start_date": today.isoformat(),
        },
    )
    assert same_account.status_code == 400
    assert "different" in same_account.json()["detail"].lower()

    bad_amount = client.post(
        "/recurring",
        json={
            "name": "Zero Amount",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Bank B"]["id"],
            "amount": "0.00",
            "frequency": "monthly",
            "day_of_month": 5,
            "start_date": today.isoformat(),
        },
    )
    assert bad_amount.status_code in (400, 422)

    bad_day = client.post(
        "/recurring",
        json={
            "name": "Day 31 Invalid",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Bank B"]["id"],
            "amount": "1000.00",
            "frequency": "monthly",
            "day_of_month": 31,
            "start_date": today.isoformat(),
        },
    )
    assert bad_day.status_code in (400, 422)


def test_recurring_reminders_and_dashboard_upcoming(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Verify due-date and +2-day overdue Telegram reminders, setting toggle, and /dashboard/upcoming."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    due_in_5 = today + datetime.timedelta(days=5)
    goal_in_10 = today + datetime.timedelta(days=10)

    # Create a recurring weekly schedule starting 5 days from today + a goal due in 10 days
    rec_resp = client.post(
        "/recurring",
        json={
            "name": "SIP Transfer",
            "from_account_id": accounts["Bank A"]["id"],
            "to_account_id": accounts["Broker Account"]["id"],
            "amount": "3000.00",
            "frequency": "weekly",
            "weekday": due_in_5.weekday(),
            "start_date": due_in_5.isoformat(),
        },
    )
    assert rec_resp.status_code == 201

    goal_resp = client.post(
        "/goals",
        json={
            "name": "Short Emergency Step",
            "account_id": accounts["Bank C"]["id"],
            "target_amount": "10000.00",
            "start_date": today.isoformat(),
            "deadline": goal_in_10.isoformat(),
            "priority": 1,
        },
    )
    assert goal_resp.status_code == 201

    # /dashboard/upcoming returns next 30 days combined & sorted by date
    upcoming = client.get("/dashboard/upcoming").json()
    assert upcoming["due_transfers_count"] >= 1
    assert upcoming["goal_deadlines_count"] == 1
    dates = [item["date"] for item in upcoming["items"]]
    assert dates == sorted(dates)
    assert upcoming["items"][0]["kind"] == "recurring_transfer"
    assert upcoming["items"][0]["date"] == due_in_5.isoformat()
    assert any(
        item["kind"] == "goal_deadline" and item["date"] == goal_in_10.isoformat()
        for item in upcoming["items"]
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
        # Day before due_in_5: 0 reminders for recurring
        with session_factory() as db:
            _, s_before, _, _ = run_daily_recurring_checks(
                db,
                reminders_enabled=True,
                now_utc=_ist_to_utc_naive(
                    (due_in_5 - datetime.timedelta(days=1)).year,
                    (due_in_5 - datetime.timedelta(days=1)).month,
                    (due_in_5 - datetime.timedelta(days=1)).day,
                ),
            )
            assert s_before == 0

        # On due date (due_in_5): sends once
        with session_factory() as db:
            _, s_due, f_due, _ = run_daily_recurring_checks(
                db,
                reminders_enabled=True,
                now_utc=_ist_to_utc_naive(due_in_5.year, due_in_5.month, due_in_5.day),
            )
            assert s_due == 1
            assert f_due == 0
            assert "RECURRING TRANSFER DUE" in sent_messages[-1]

        # Re-run same day & day + 1: 0 new reminders
        for delta in (0, 1):
            d_check = due_in_5 + datetime.timedelta(days=delta)
            with session_factory() as db:
                _, s_mid, _, _ = run_daily_recurring_checks(
                    db,
                    reminders_enabled=True,
                    now_utc=_ist_to_utc_naive(d_check.year, d_check.month, d_check.day),
                )
                assert s_mid == 0

        # At due_date + 2: still pending -> sends overdue follow-up once
        d_plus_2 = due_in_5 + datetime.timedelta(days=2)
        with session_factory() as db:
            _, s_over, _, _ = run_daily_recurring_checks(
                db,
                reminders_enabled=True,
                now_utc=_ist_to_utc_naive(d_plus_2.year, d_plus_2.month, d_plus_2.day),
            )
            assert s_over == 1
            assert "OVERDUE" in sent_messages[-1]

        # At due_date + 3: does not repeat
        d_plus_3 = due_in_5 + datetime.timedelta(days=3)
        with session_factory() as db:
            _, s_after, _, _ = run_daily_recurring_checks(
                db,
                reminders_enabled=True,
                now_utc=_ist_to_utc_naive(d_plus_3.year, d_plus_3.month, d_plus_3.day),
            )
            assert s_after == 0

    assert len(sent_messages) == 2

    # Separate recurring_reminders_enabled setting suppresses Telegram reminders cleanly
    toggled = client.put("/settings", json={"recurring_reminders_enabled": False})
    assert toggled.status_code == 200
    assert toggled.json()["recurring_reminders_enabled"] is False
    assert toggled.json()["goal_reminders_enabled"] is True

    d_next = due_in_5 + datetime.timedelta(days=7)
    daily_res = run_daily_goal_job(
        session_factory,
        now_utc=_ist_to_utc_naive(d_next.year, d_next.month, d_next.day),
    )
    assert daily_res.recurring_reminders_enabled is False
    assert daily_res.recurring_reminders_sent == 0
