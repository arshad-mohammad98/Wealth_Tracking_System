"""Goal calculations (pure functions), CRUD services, and daily reminder checks."""

from dataclasses import dataclass
import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
import logging

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session, joinedload

from backend.models import Account, Goal, GoalReminderSent, StockTrade, Transaction
from backend.schemas import (
    TWO_PLACES,
    DailyGoalJobResponse,
    GoalCreate,
    GoalRead,
    GoalUpdate,
    MissedGoalSuggestions,
)
from backend.services.ledger import (
    NotFoundError,
    ValidationError,
    _signed_effect_for_account,
    compute_account_balances,
)
from backend.services.notify import send_telegram_message
from backend.time_utils import format_ist, ist_date_of, utc_now_naive

logger = logging.getLogger(__name__)

PACE_WINDOW_DAYS = 90
AHEAD_BUFFER_DAYS = 7


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class GoalMetrics:
    """Computed metrics and tracking status for one goal."""

    current_amount: Decimal
    remaining_amount: Decimal
    days_left: int
    required_per_day: Decimal
    required_per_week: Decimal
    required_per_month: Decimal
    actual_pace_per_day: Decimal
    projected_completion_date: datetime.date | None
    projected_reason: str | None
    progress_pct: Decimal
    stored_status: str
    tracking_status: str
    suggested_new_deadline: datetime.date | None
    suggested_monthly_amount: Decimal | None
    suggestion_note: str | None


def compute_account_daily_pace(
    account_id: int,
    account_type: str,
    tx_rows: list[tuple[datetime.date, int, int | None, str, str | None, Decimal]],
    *,
    today: datetime.date,
    trade_cash_rows: list[tuple[datetime.date, str, int, Decimal, Decimal]] | None = None,
) -> Decimal:
    """Compute average net daily change over the last 90 days (or since first tx if younger)."""
    relevant_txs: list[tuple[datetime.date, Decimal]] = []
    for tx_date, tx_acc_id, tx_to_acc_id, tx_type, direction, amount in tx_rows:
        if tx_date > today:
            continue
        delta = _signed_effect_for_account(
            account_id, tx_acc_id, tx_to_acc_id, tx_type, direction, amount
        )
        if delta != Decimal("0.00"):
            relevant_txs.append((tx_date, delta))

    if account_type == "broker" and trade_cash_rows:
        for t_date, side, qty, price, charges in trade_cash_rows:
            if t_date > today:
                continue
            gross = Decimal(qty) * _q(price)
            fee = _q(charges)
            t_delta = -(gross + fee) if side == "buy" else (gross - fee)
            relevant_txs.append((t_date, t_delta))

    if not relevant_txs:
        return Decimal("0")

    first_date = min(d for d, _ in relevant_txs)
    cutoff = today - datetime.timedelta(days=PACE_WINDOW_DAYS)
    window_start = max(first_date, cutoff)
    span_days = max((today - window_start).days, 1)

    net_change = sum((delta for d, delta in relevant_txs if d >= window_start), Decimal("0.00"))
    return net_change / Decimal(span_days)


def calculate_goal_metrics(
    *,
    target_amount: Decimal,
    current_amount: Decimal,
    deadline: datetime.date,
    today: datetime.date,
    exact_pace_per_day: Decimal,
    stored_status: str,
) -> GoalMetrics:
    """Pure calculation of remaining, required pace, projection, status, and missed suggestions."""
    target = _q(target_amount)
    current = _q(current_amount)
    remaining = max(target - current, Decimal("0.00"))
    days_left = max((deadline - today).days, 0)

    if remaining == Decimal("0.00"):
        req_day = Decimal("0.00")
        req_week = Decimal("0.00")
        req_month = Decimal("0.00")
    elif days_left == 0:
        req_day = remaining
        req_week = remaining
        req_month = remaining
    else:
        req_day = _q(remaining / Decimal(days_left))
        weeks_left = max(Decimal(days_left) / Decimal("7"), Decimal("1"))
        months_left = max(Decimal(days_left) / Decimal("30"), Decimal("1"))
        req_week = _q(remaining / weeks_left)
        req_month = _q(remaining / months_left)

    pace_display = _q(exact_pace_per_day)

    if target > Decimal("0.00"):
        raw_pct = (current / target) * Decimal("100")
        progress_pct = _q(min(max(raw_pct, Decimal("0.00")), Decimal("100.00")))
    else:
        progress_pct = Decimal("0.00")

    projected_date: datetime.date | None = None
    projected_reason: str | None = None
    if remaining == Decimal("0.00"):
        projected_date = today
    elif exact_pace_per_day > Decimal("0"):
        days_needed = int((remaining / exact_pace_per_day).to_integral_value(rounding=ROUND_CEILING))
        projected_date = today + datetime.timedelta(days=days_needed)
    else:
        projected_date = None
        projected_reason = "not reachable at current pace"

    next_stored_status = stored_status
    if stored_status == "cancelled":
        tracking_status = "cancelled"
    elif stored_status == "completed" or current >= target:
        next_stored_status = "completed"
        tracking_status = "completed"
    elif stored_status == "missed" or today > deadline:
        next_stored_status = "missed"
        tracking_status = "missed"
    else:
        if projected_date is not None and projected_date <= deadline - datetime.timedelta(
            days=AHEAD_BUFFER_DAYS
        ):
            tracking_status = "ahead"
        elif projected_date is not None and projected_date <= deadline:
            tracking_status = "on_track"
        else:
            tracking_status = "behind"

    suggested_new_deadline: datetime.date | None = None
    suggested_monthly_amount: Decimal | None = None
    suggestion_note: str | None = None

    if tracking_status == "missed" and remaining > Decimal("0.00"):
        if projected_date is not None:
            suggested_new_deadline = max(projected_date, today + datetime.timedelta(days=7))
        else:
            suggested_new_deadline = today + datetime.timedelta(days=30)

        if exact_pace_per_day > Decimal("0"):
            current_monthly_pace = exact_pace_per_day * Decimal("30")
            suggested_monthly_amount = _q(
                min(remaining, max(current_monthly_pace * Decimal("1.5"), remaining / Decimal("3")))
            )
        else:
            suggested_monthly_amount = remaining

        suggestion_note = (
            f"Extend deadline to {suggested_new_deadline.isoformat()} or "
            f"increase monthly savings to Rs {suggested_monthly_amount:.2f}/month."
        )

    return GoalMetrics(
        current_amount=current,
        remaining_amount=remaining,
        days_left=days_left,
        required_per_day=req_day,
        required_per_week=req_week,
        required_per_month=req_month,
        actual_pace_per_day=pace_display,
        projected_completion_date=projected_date,
        projected_reason=projected_reason,
        progress_pct=progress_pct,
        stored_status=next_stored_status,
        tracking_status=tracking_status,
        suggested_new_deadline=suggested_new_deadline,
        suggested_monthly_amount=suggested_monthly_amount,
        suggestion_note=suggestion_note,
    )


def determine_reminder_type(
    *,
    tracking_status: str,
    days_left: int,
    remaining_amount: Decimal,
) -> str | None:
    """Determine which deadline/missed reminder applies today, if any."""
    if tracking_status in {"completed", "cancelled"} or remaining_amount <= Decimal("0.00"):
        return None
    if tracking_status == "missed":
        return "missed"
    if days_left == 0:
        return "d0"
    if days_left <= 7:
        return "d7"
    if days_left <= 30:
        return "d30"
    return None


def build_goal_reminder_message(
    *,
    goal_name: str,
    account_name: str,
    reminder_type: str,
    current_amount: Decimal,
    target_amount: Decimal,
    required_per_month: Decimal,
    days_left: int,
    deadline: datetime.date,
    now_utc: datetime.datetime,
) -> str:
    """Format a Telegram goal reminder message."""
    label_map = {
        "d30": "GOAL REMINDER (30 DAYS)",
        "d7": "GOAL REMINDER (7 DAYS)",
        "d0": "GOAL DEADLINE TODAY",
        "missed": "GOAL DEADLINE MISSED",
    }
    heading = label_map.get(reminder_type, "GOAL REMINDER")
    return (
        f"[{heading}] {goal_name}\n"
        f"Bucket: {account_name}\n"
        f"Current / Target: Rs {_q(current_amount):.2f} / Rs {_q(target_amount):.2f}\n"
        f"Needed per Month: Rs {_q(required_per_month):.2f}\n"
        f"Days Left: {days_left} (Deadline: {deadline.isoformat()})\n"
        f"Time: {format_ist(now_utc)}"
    )


def _sync_goal_state_and_build_read(
    db: Session,
    goal: Goal,
    *,
    balances: dict[int, Decimal],
    tx_rows_by_account: dict[int, list[tuple[datetime.date, int, int | None, str, str | None, Decimal]]],
    trade_cash_rows: list[tuple[datetime.date, str, int, Decimal, Decimal]],
    today: datetime.date,
    now_utc: datetime.datetime,
) -> tuple[GoalRead, GoalMetrics, bool]:
    current_bal = balances.get(goal.account_id, Decimal("0.00"))
    exact_pace = compute_account_daily_pace(
        goal.account_id,
        goal.account.type,
        tx_rows_by_account.get(goal.account_id, []),
        today=today,
        trade_cash_rows=trade_cash_rows if goal.account.type == "broker" else None,
    )
    metrics = calculate_goal_metrics(
        target_amount=goal.target_amount,
        current_amount=current_bal,
        deadline=goal.deadline,
        today=today,
        exact_pace_per_day=exact_pace,
        stored_status=goal.status,
    )

    state_changed = False
    if metrics.stored_status != goal.status:
        goal.status = metrics.stored_status
        if metrics.stored_status == "completed" and goal.completed_at is None:
            goal.completed_at = now_utc
        state_changed = True

    suggestions = (
        MissedGoalSuggestions(
            suggested_new_deadline=metrics.suggested_new_deadline,
            suggested_monthly_amount=metrics.suggested_monthly_amount,
            note=metrics.suggestion_note or "",
        )
        if metrics.suggested_new_deadline is not None
        and metrics.suggested_monthly_amount is not None
        else None
    )

    goal_read = GoalRead(
        id=goal.id,
        name=goal.name,
        account_id=goal.account_id,
        account_name=goal.account.name,
        target_amount=_q(goal.target_amount),
        current_amount=metrics.current_amount,
        remaining_amount=metrics.remaining_amount,
        start_date=goal.start_date,
        deadline=goal.deadline,
        days_left=metrics.days_left,
        priority=goal.priority,
        status=goal.status,  # type: ignore[arg-type]
        tracking_status=metrics.tracking_status,  # type: ignore[arg-type]
        progress_pct=metrics.progress_pct,
        required_per_day=metrics.required_per_day,
        required_per_week=metrics.required_per_week,
        required_per_month=metrics.required_per_month,
        actual_pace_per_day=_q(metrics.actual_pace_per_day),
        projected_completion_date=metrics.projected_completion_date,
        projected_reason=metrics.projected_reason,
        missed_suggestions=suggestions,
        completed_at=goal.completed_at,
        completed_at_ist=format_ist(goal.completed_at),
        created_at=goal.created_at,
    )
    return goal_read, metrics, state_changed


def _load_account_activity(
    db: Session,
    account_ids: set[int],
) -> tuple[
    dict[int, list[tuple[datetime.date, int, int | None, str, str | None, Decimal]]],
    list[tuple[datetime.date, str, int, Decimal, Decimal]],
]:
    if not account_ids:
        return {}, []
    rows = db.execute(
        select(
            Transaction.date,
            Transaction.account_id,
            Transaction.to_account_id,
            Transaction.type,
            Transaction.direction,
            Transaction.amount,
        ).where(
            or_(
                Transaction.account_id.in_(account_ids),
                Transaction.to_account_id.in_(account_ids),
            )
        )
    ).all()

    by_account: dict[int, list[tuple[datetime.date, int, int | None, str, str | None, Decimal]]] = {}
    for row in rows:
        t_date, acc_id, to_acc_id, tx_type, direction, amount = row
        tup = (t_date, acc_id, to_acc_id, tx_type, direction, amount)
        if acc_id in account_ids:
            by_account.setdefault(acc_id, []).append(tup)
        if to_acc_id is not None and to_acc_id in account_ids and to_acc_id != acc_id:
            by_account.setdefault(to_acc_id, []).append(tup)

    trade_rows = list(
        db.execute(
            select(
                StockTrade.trade_date,
                StockTrade.side,
                StockTrade.quantity,
                StockTrade.price,
                StockTrade.charges,
            )
        ).all()
    )
    return by_account, trade_rows  # type: ignore[return-value]


def list_goals(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> list[GoalRead]:
    """Return all goals ordered by priority, deadline, ID with synced calculations."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    goals = (
        db.execute(
            select(Goal)
            .options(joinedload(Goal.account))
            .order_by(Goal.priority.asc(), Goal.deadline.asc(), Goal.id.asc())
        )
        .scalars()
        .all()
    )
    if not goals:
        return []

    balances = compute_account_balances(db)
    acc_ids = {g.account_id for g in goals}
    tx_by_acc, trade_rows = _load_account_activity(db, acc_ids)

    results: list[GoalRead] = []
    dirty = False
    for goal in goals:
        goal_read, _, changed = _sync_goal_state_and_build_read(
            db,
            goal,
            balances=balances,
            tx_rows_by_account=tx_by_acc,
            trade_cash_rows=trade_rows,
            today=today,
            now_utc=ref_now,
        )
        if changed:
            dirty = True
        results.append(goal_read)

    if dirty:
        db.commit()

    return results


def _build_single_goal_read(
    db: Session,
    goal: Goal,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    balances = compute_account_balances(db)
    tx_by_acc, trade_rows = _load_account_activity(db, {goal.account_id})
    goal_read, _, changed = _sync_goal_state_and_build_read(
        db,
        goal,
        balances=balances,
        tx_rows_by_account=tx_by_acc,
        trade_cash_rows=trade_rows,
        today=today,
        now_utc=ref_now,
    )
    if changed:
        db.commit()
    return goal_read


def create_goal(
    db: Session,
    payload: GoalCreate,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    """Validate and create a new goal with future deadline."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    if payload.deadline <= payload.start_date:
        raise ValidationError("Deadline must be after start_date.")
    if payload.deadline <= today:
        raise ValidationError("Deadline must be in the future when creating a goal.")

    account = db.get(Account, payload.account_id)
    if account is None or not account.is_active:
        raise ValidationError("Goal account must exist and be active.")

    goal = Goal(
        name=payload.name,
        account_id=payload.account_id,
        target_amount=_q(payload.target_amount),
        start_date=payload.start_date,
        deadline=payload.deadline,
        priority=payload.priority,
        status="active",
        completed_at=None,
    )
    db.add(goal)
    db.commit()

    loaded = db.execute(
        select(Goal).options(joinedload(Goal.account)).where(Goal.id == goal.id)
    ).scalar_one()
    return _build_single_goal_read(db, loaded, now_utc=ref_now)


def update_goal(
    db: Session,
    goal_id: int,
    payload: GoalUpdate,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    """Update an existing goal and re-evaluate status."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    goal = db.execute(
        select(Goal).options(joinedload(Goal.account)).where(Goal.id == goal_id)
    ).scalar_one_or_none()
    if goal is None:
        raise NotFoundError("Goal not found.")

    if goal.status in {"completed", "cancelled"}:
        raise ValidationError(f"Cannot edit a goal that is already {goal.status}.")

    if payload.deadline <= payload.start_date:
        raise ValidationError("Deadline must be after start_date.")

    account = db.get(Account, payload.account_id)
    if account is None or not account.is_active:
        raise ValidationError("Goal account must exist and be active.")

    goal.name = payload.name
    goal.account_id = payload.account_id
    goal.target_amount = _q(payload.target_amount)
    goal.start_date = payload.start_date
    goal.deadline = payload.deadline
    goal.priority = payload.priority
    if goal.status == "missed" and payload.deadline >= today:
        goal.status = "active"

    db.commit()
    db.refresh(goal)
    loaded = db.execute(
        select(Goal).options(joinedload(Goal.account)).where(Goal.id == goal.id)
    ).scalar_one()
    return _build_single_goal_read(db, loaded, now_utc=ref_now)


def delete_goal(db: Session, goal_id: int) -> None:
    """Delete a goal and its sent reminder history."""
    goal = db.get(Goal, goal_id)
    if goal is None:
        raise NotFoundError("Goal not found.")
    db.execute(delete(GoalReminderSent).where(GoalReminderSent.goal_id == goal_id))
    db.delete(goal)
    db.commit()


def complete_goal(
    db: Session,
    goal_id: int,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    """Mark a goal as completed once."""
    ref_now = now_utc or utc_now_naive()
    goal = db.execute(
        select(Goal).options(joinedload(Goal.account)).where(Goal.id == goal_id)
    ).scalar_one_or_none()
    if goal is None:
        raise NotFoundError("Goal not found.")
    if goal.status == "cancelled":
        raise ValidationError("Cannot complete a cancelled goal.")

    if goal.status != "completed":
        goal.status = "completed"
    if goal.completed_at is None:
        goal.completed_at = ref_now
    db.commit()
    db.refresh(goal)
    return _build_single_goal_read(db, goal, now_utc=ref_now)


def cancel_goal(
    db: Session,
    goal_id: int,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    """Mark an active or missed goal as cancelled."""
    ref_now = now_utc or utc_now_naive()
    goal = db.execute(
        select(Goal).options(joinedload(Goal.account)).where(Goal.id == goal_id)
    ).scalar_one_or_none()
    if goal is None:
        raise NotFoundError("Goal not found.")
    if goal.status == "completed":
        raise ValidationError("Cannot cancel an already completed goal.")

    goal.status = "cancelled"
    db.commit()
    db.refresh(goal)
    return _build_single_goal_read(db, goal, now_utc=ref_now)


def run_daily_goal_checks(
    db: Session,
    *,
    reminders_enabled: bool,
    now_utc: datetime.datetime | None = None,
) -> DailyGoalJobResponse:
    """Update goal statuses and send once-per-type Telegram deadline/missed reminders."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    goals = (
        db.execute(
            select(Goal)
            .options(joinedload(Goal.account))
            .order_by(Goal.priority.asc(), Goal.deadline.asc(), Goal.id.asc())
        )
        .scalars()
        .all()
    )

    balances = compute_account_balances(db) if goals else {}
    acc_ids = {g.account_id for g in goals}
    tx_by_acc, trade_rows = _load_account_activity(db, acc_ids)

    sent_pairs = set(
        db.execute(select(GoalReminderSent.goal_id, GoalReminderSent.reminder_type)).all()
    )

    completed_count = 0
    missed_count = 0
    reminders_sent = 0
    reminders_failed = 0
    details: list[str] = []

    for goal in goals:
        prev_status = goal.status
        goal_read, metrics, _ = _sync_goal_state_and_build_read(
            db,
            goal,
            balances=balances,
            tx_rows_by_account=tx_by_acc,
            trade_cash_rows=trade_rows,
            today=today,
            now_utc=ref_now,
        )
        if goal.status == "completed" and prev_status != "completed":
            completed_count += 1
            details.append(f"Goal '{goal.name}' marked completed.")
        elif goal.status == "missed" and prev_status != "missed":
            missed_count += 1
            details.append(f"Goal '{goal.name}' marked missed.")

        if not reminders_enabled:
            continue

        reminder_type = determine_reminder_type(
            tracking_status=goal_read.tracking_status,
            days_left=goal_read.days_left,
            remaining_amount=goal_read.remaining_amount,
        )
        if reminder_type is None or (goal.id, reminder_type) in sent_pairs:
            continue

        msg = build_goal_reminder_message(
            goal_name=goal.name,
            account_name=goal.account.name,
            reminder_type=reminder_type,
            current_amount=metrics.current_amount,
            target_amount=goal.target_amount,
            required_per_month=metrics.required_per_month,
            days_left=metrics.days_left,
            deadline=goal.deadline,
            now_utc=ref_now,
        )
        sent_ok, send_detail = send_telegram_message(msg)
        if sent_ok:
            db.add(
                GoalReminderSent(
                    goal_id=goal.id,
                    reminder_type=reminder_type,
                    sent_at=ref_now,
                )
            )
            sent_pairs.add((goal.id, reminder_type))
            reminders_sent += 1
            details.append(f"Sent {reminder_type} reminder for '{goal.name}'.")
        else:
            reminders_failed += 1
            logger.warning(
                "Failed to send %s reminder for goal %s (%s): %s",
                reminder_type,
                goal.id,
                goal.name,
                send_detail,
            )
            details.append(f"Reminder {reminder_type} failed for '{goal.name}': {send_detail}")

    db.commit()

    return DailyGoalJobResponse(
        ran_at=ref_now,
        ran_at_ist=format_ist(ref_now) or "",
        reminders_enabled=reminders_enabled,
        goals_checked=len(goals),
        completed_count=completed_count,
        missed_count=missed_count,
        reminders_sent=reminders_sent,
        reminders_failed=reminders_failed,
        details=details,
    )
