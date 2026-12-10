"""Phase 4A (Part 1) tests: goals with deadlines, pace math, status transitions, and daily reminders."""

import datetime
from decimal import Decimal
from unittest.mock import Mock, patch

import requests
from sqlalchemy.orm import Session, sessionmaker

from backend.models import Account, GoalReminderSent
from backend.services.goals import (
    calculate_goal_metrics,
    compute_account_daily_pace,
    run_daily_goal_checks,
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


def _add_income(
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
            "note": "Goal funding",
        },
    )
    assert resp.status_code == 201


def test_goal_math_calculations() -> None:
    """Required per day/week/month, progress %, and non-negative remaining math are exact."""
    today = datetime.date(2026, 12, 10)
    deadline_60d = datetime.date(2027, 2, 8)  # exactly 60 days after today

    metrics = calculate_goal_metrics(
        target_amount=Decimal("10000.00"),
        current_amount=Decimal("4000.00"),
        deadline=deadline_60d,
        today=today,
        exact_pace_per_day=Decimal("120.00"),
        stored_status="active",
    )

    assert metrics.remaining_amount == Decimal("6000.00")
    assert metrics.days_left == 60
    assert metrics.progress_pct == Decimal("40.00")
    assert metrics.required_per_day == Decimal("100.00")
    assert metrics.required_per_week == Decimal("700.00")
    assert metrics.required_per_month == Decimal("3000.00")

    # Over-funded account clamps remaining to 0.00 and progress to 100.00%
    overfunded = calculate_goal_metrics(
        target_amount=Decimal("10000.00"),
        current_amount=Decimal("12500.00"),
        deadline=deadline_60d,
        today=today,
        exact_pace_per_day=Decimal("120.00"),
        stored_status="active",
    )
    assert overfunded.remaining_amount == Decimal("0.00")
    assert overfunded.progress_pct == Decimal("100.00")
    assert overfunded.required_per_day == Decimal("0.00")
    assert overfunded.required_per_week == Decimal("0.00")
    assert overfunded.required_per_month == Decimal("0.00")
    assert overfunded.tracking_status == "completed"

    # Zero days left with remaining > 0 shows full remaining across day/week/month
    due_today = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("3200.00"),
        deadline=today,
        today=today,
        exact_pace_per_day=Decimal("100.00"),
        stored_status="active",
    )
    assert due_today.days_left == 0
    assert due_today.required_per_day == Decimal("1800.00")
    assert due_today.required_per_week == Decimal("1800.00")
    assert due_today.required_per_month == Decimal("1800.00")


def test_goal_statuses_fixed_dates() -> None:
    """Verify ahead, on_track, behind, completed, and missed statuses with fixed dates."""
    today = datetime.date(2026, 12, 10)
    deadline = datetime.date(2027, 1, 9)  # 30 days left

    # Remaining 3000 @ pace 150/day -> projected in 20 days (10 days before deadline >= 7) -> ahead
    ahead = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("2000.00"),
        deadline=deadline,
        today=today,
        exact_pace_per_day=Decimal("150.00"),
        stored_status="active",
    )
    assert ahead.projected_completion_date == datetime.date(2026, 12, 30)
    assert ahead.tracking_status == "ahead"

    # Remaining 3000 @ pace 120/day -> projected in 25 days (5 days before deadline < 7) -> on_track
    on_track = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("2000.00"),
        deadline=deadline,
        today=today,
        exact_pace_per_day=Decimal("120.00"),
        stored_status="active",
    )
    assert on_track.projected_completion_date == datetime.date(2027, 1, 4)
    assert on_track.tracking_status == "on_track"

    # Exact deadline hit (30 days needed) -> on_track
    exact_deadline = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("2000.00"),
        deadline=deadline,
        today=today,
        exact_pace_per_day=Decimal("100.00"),
        stored_status="active",
    )
    assert exact_deadline.projected_completion_date == deadline
    assert exact_deadline.tracking_status == "on_track"

    # Remaining 3000 @ pace 50/day -> projected in 60 days (after deadline) -> behind
    behind = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("2000.00"),
        deadline=deadline,
        today=today,
        exact_pace_per_day=Decimal("50.00"),
        stored_status="active",
    )
    assert behind.projected_completion_date == datetime.date(2027, 2, 8)
    assert behind.tracking_status == "behind"

    # Current == Target -> completed
    completed = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("5000.00"),
        deadline=deadline,
        today=today,
        exact_pace_per_day=Decimal("0.00"),
        stored_status="active",
    )
    assert completed.tracking_status == "completed"
    assert completed.stored_status == "completed"

    # Past deadline with remaining > 0 -> missed + recovery suggestions
    missed = calculate_goal_metrics(
        target_amount=Decimal("5000.00"),
        current_amount=Decimal("2000.00"),
        deadline=deadline,
        today=datetime.date(2027, 1, 10),
        exact_pace_per_day=Decimal("100.00"),
        stored_status="active",
    )
    assert missed.days_left == 0
    assert missed.tracking_status == "missed"
    assert missed.stored_status == "missed"
    assert missed.suggested_new_deadline is not None
    assert missed.suggested_monthly_amount is not None


def test_projected_date_null_when_pace_zero_or_negative() -> None:
    """Projected completion date is null when account pace is zero or negative."""
    today = datetime.date(2026, 12, 10)
    deadline = datetime.date(2027, 1, 15)

    for bad_pace in (Decimal("0.00"), Decimal("-25.50")):
        res = calculate_goal_metrics(
            target_amount=Decimal("10000.00"),
            current_amount=Decimal("2000.00"),
            deadline=deadline,
            today=today,
            exact_pace_per_day=bad_pace,
            stored_status="active",
        )
        assert res.projected_completion_date is None
        assert res.projected_reason == "not reachable at current pace"
        assert res.tracking_status == "behind"

    # Compute pace directly from net negative transactions in last 90 days
    pace = compute_account_daily_pace(
        1,
        "bank",
        [
            (datetime.date(2026, 12, 1), 1, None, "income", None, Decimal("1000.00")),
            (datetime.date(2026, 12, 5), 1, None, "expense", None, Decimal("1900.00")),
        ],
        today=today,
    )
    assert pace == Decimal("-100")


def test_goal_validation_and_crud_lifecycle(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Validate amount > 0, deadline > start_date, future deadline on create, active bucket, and priority order."""
    accounts = _accounts_by_name(client)
    bank_b_id = accounts["Bank B"]["id"]
    bank_c_id = accounts["Bank C"]["id"]

    today = ist_date_of(utc_now_naive())
    past_day = (today - datetime.timedelta(days=5)).isoformat()
    tomorrow = (today + datetime.timedelta(days=1)).isoformat()
    in_30d = (today + datetime.timedelta(days=30)).isoformat()
    in_60d = (today + datetime.timedelta(days=60)).isoformat()

    # Non-positive target_amount rejected
    bad_amount = client.post(
        "/goals",
        json={
            "name": "Zero Target",
            "account_id": bank_c_id,
            "target_amount": "0.00",
            "start_date": today.isoformat(),
            "deadline": in_30d,
            "priority": 1,
        },
    )
    assert bad_amount.status_code in (400, 422)

    # Deadline equal to or before start_date rejected
    bad_dates = client.post(
        "/goals",
        json={
            "name": "Inverted Dates",
            "account_id": bank_c_id,
            "target_amount": "5000.00",
            "start_date": in_30d,
            "deadline": in_30d,
            "priority": 1,
        },
    )
    assert bad_dates.status_code == 400
    assert "after start_date" in bad_dates.json()["detail"].lower()

    # Non-future deadline on create rejected
    past_deadline = client.post(
        "/goals",
        json={
            "name": "Past Deadline",
            "account_id": bank_c_id,
            "target_amount": "5000.00",
            "start_date": (today - datetime.timedelta(days=10)).isoformat(),
            "deadline": past_day,
            "priority": 1,
        },
    )
    assert past_deadline.status_code == 400
    assert "future" in past_deadline.json()["detail"].lower()

    # Inactive account rejected
    with session_factory() as db:
        bank_b_row = db.get(Account, bank_b_id)
        assert bank_b_row is not None
        bank_b_row.is_active = False
        db.commit()

    inactive_resp = client.post(
        "/goals",
        json={
            "name": "Inactive Bucket Goal",
            "account_id": bank_b_id,
            "target_amount": "5000.00",
            "start_date": today.isoformat(),
            "deadline": in_30d,
            "priority": 1,
        },
    )
    assert inactive_resp.status_code == 400
    assert "active" in inactive_resp.json()["detail"].lower()

    # Re-enable Bank B and create two goals with priority 3 and 1
    with session_factory() as db:
        bank_b_row = db.get(Account, bank_b_id)
        assert bank_b_row is not None
        bank_b_row.is_active = True
        db.commit()

    g_low_prio = client.post(
        "/goals",
        json={
            "name": "Laptop Upgrade",
            "account_id": bank_b_id,
            "target_amount": "40000.00",
            "start_date": today.isoformat(),
            "deadline": in_60d,
            "priority": 3,
        },
    )
    assert g_low_prio.status_code == 201

    g_high_prio = client.post(
        "/goals",
        json={
            "name": "Emergency Buffer",
            "account_id": bank_c_id,
            "target_amount": "20000.00",
            "start_date": today.isoformat(),
            "deadline": in_30d,
            "priority": 1,
        },
    )
    assert g_high_prio.status_code == 201
    goal_id_high = g_high_prio.json()["id"]
    goal_id_low = g_low_prio.json()["id"]

    listed = client.get("/goals").json()
    assert [g["name"] for g in listed] == ["Emergency Buffer", "Laptop Upgrade"]

    # Edit priority & target amount
    updated = client.put(
        f"/goals/{goal_id_low}",
        json={
            "name": "Laptop Upgrade Pro",
            "account_id": bank_b_id,
            "target_amount": "45000.00",
            "start_date": today.isoformat(),
            "deadline": tomorrow,
            "priority": 2,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Laptop Upgrade Pro"

    # Complete & cancel actions
    completed = client.post(f"/goals/{goal_id_high}/complete")
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    assert completed.json()["completed_at"] is not None

    cancelled = client.post(f"/goals/{goal_id_low}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    deleted = client.delete(f"/goals/{goal_id_low}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_daily_reminders_fire_once_per_type_and_respect_setting(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Verify d30, d7, d0, and missed reminders fire once each and honor goal_reminders_enabled."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    start = today - datetime.timedelta(days=10)
    deadline = today + datetime.timedelta(days=40)

    _add_income(client, account_name="Bank C", amount="5000.00", tx_date=start.isoformat())

    resp = client.post(
        "/goals",
        json={
            "name": "Emergency Cushion",
            "account_id": accounts["Bank C"]["id"],
            "target_amount": "20000.00",
            "start_date": today.isoformat(),
            "deadline": deadline.isoformat(),
            "priority": 1,
        },
    )
    assert resp.status_code == 201
    goal_id = resp.json()["id"]

    sent_messages: list[str] = []

    def fake_post(_url: str, json: dict, timeout: float = 10.0) -> Mock:
        sent_messages.append(json["text"])
        m = Mock()
        m.status_code = 200
        m.json.return_value = {"ok": True}
        return m

    def _run_on(target_date: datetime.date):
        utc_dt = _ist_to_utc_naive(target_date.year, target_date.month, target_date.day, 9, 0)
        with session_factory() as db:
            return run_daily_goal_checks(db, reminders_enabled=True, now_utc=utc_dt)

    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        ),
        patch("backend.services.notify.requests.post", side_effect=fake_post),
    ):
        # At 35 days left (> 30): no reminder yet
        r35 = _run_on(deadline - datetime.timedelta(days=35))
        assert r35.reminders_sent == 0

        # At 30 days left: d30 fires once
        r30 = _run_on(deadline - datetime.timedelta(days=30))
        assert r30.reminders_sent == 1
        assert "GOAL REMINDER (30 DAYS)" in sent_messages[-1]
        assert "Emergency Cushion" in sent_messages[-1]
        assert "Bank C" in sent_messages[-1]
        assert "Needed per Month:" in sent_messages[-1]

        # At 29 days left: d30 already sent -> 0 new messages
        r29 = _run_on(deadline - datetime.timedelta(days=29))
        assert r29.reminders_sent == 0

        # At 7 days left: d7 fires once
        r7 = _run_on(deadline - datetime.timedelta(days=7))
        assert r7.reminders_sent == 1
        assert "GOAL REMINDER (7 DAYS)" in sent_messages[-1]

        # At 6 days left: d7 not duplicated
        r6 = _run_on(deadline - datetime.timedelta(days=6))
        assert r6.reminders_sent == 0

        # On deadline (0 days left): d0 fires once
        r0 = _run_on(deadline)
        assert r0.reminders_sent == 1
        assert "GOAL DEADLINE TODAY" in sent_messages[-1]

        # Next day (deadline passed): goal transitions to missed & sends missed once
        r_missed = _run_on(deadline + datetime.timedelta(days=1))
        assert r_missed.missed_count == 1
        assert r_missed.reminders_sent == 1
        assert "GOAL DEADLINE MISSED" in sent_messages[-1]

        # Day after missed: neither missed transition nor reminder repeats
        r_missed_again = _run_on(deadline + datetime.timedelta(days=2))
        assert r_missed_again.missed_count == 0
        assert r_missed_again.reminders_sent == 0

    assert len(sent_messages) == 4
    with session_factory() as db:
        rows = db.query(GoalReminderSent).filter(GoalReminderSent.goal_id == goal_id).all()
        assert {r.reminder_type for r in rows} == {"d30", "d7", "d0", "missed"}

    # Turning off goal_reminders_enabled does NOT pause monitoring_paused
    toggled = client.put(
        "/settings",
        json={"goal_reminders_enabled": False},
    )
    assert toggled.status_code == 200
    assert toggled.json()["goal_reminders_enabled"] is False
    assert toggled.json()["monitoring_paused"] is False

    # Manual /jobs/daily/run endpoint succeeds cleanly
    job_resp = client.post("/jobs/daily/run")
    assert job_resp.status_code == 200
    assert job_resp.json()["reminders_enabled"] is False
    assert job_resp.json()["goals_checked"] == 1


def test_telegram_failure_on_goal_reminder_logs_and_does_not_crash(
    client: ASGITestClient,
    session_factory: sessionmaker[Session],
) -> None:
    """Telegram network failures do not crash the daily job and allow retry next run."""
    accounts = _accounts_by_name(client)
    today = ist_date_of(utc_now_naive())
    deadline = today + datetime.timedelta(days=5)

    resp = client.post(
        "/goals",
        json={
            "name": "Travel Fund",
            "account_id": accounts["Bank B"]["id"],
            "target_amount": "15000.00",
            "start_date": today.isoformat(),
            "deadline": deadline.isoformat(),
            "priority": 1,
        },
    )
    assert resp.status_code == 201
    goal_id = resp.json()["id"]

    utc_dt = _ist_to_utc_naive(today.year, today.month, today.day, 9, 0)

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
        with session_factory() as db:
            res_fail = run_daily_goal_checks(db, reminders_enabled=True, now_utc=utc_dt)

    assert res_fail.goals_checked == 1
    assert res_fail.reminders_sent == 0
    assert res_fail.reminders_failed == 1

    # Because delivery failed, d7 reminder can succeed cleanly on retry
    with (
        patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        ),
        patch("backend.services.notify.requests.post") as mock_post,
    ):
        ok_resp = Mock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {"ok": True}
        mock_post.return_value = ok_resp

        with session_factory() as db:
            res_ok = run_daily_goal_checks(db, reminders_enabled=True, now_utc=utc_dt)

    assert res_ok.reminders_sent == 1
    assert res_ok.reminders_failed == 0
    with session_factory() as db:
        rows = db.query(GoalReminderSent).filter(GoalReminderSent.goal_id == goal_id).all()
        assert [r.reminder_type for r in rows] == ["d7"]
