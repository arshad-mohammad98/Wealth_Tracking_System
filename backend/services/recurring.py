"""Recurring transfer reminder schedules, idempotent occurrences, confirmations, and upcoming feed."""

import datetime
from decimal import Decimal, ROUND_HALF_UP
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload

from backend.models import Account, RecurringOccurrence, RecurringTransfer, Transaction
from backend.schemas import (
    TWO_PLACES,
    DashboardUpcomingItem,
    DashboardUpcomingRead,
    RecurringDoneRequest,
    RecurringOccurrenceRead,
    RecurringTransferCreate,
    RecurringTransferRead,
    RecurringTransferUpdate,
    TransactionCreate,
)
from backend.services import goals as goal_services
from backend.services.ledger import NotFoundError, ValidationError, create_transaction
from backend.services.notify import send_telegram_message
from backend.time_utils import format_ist, ist_date_of, utc_now_naive

logger = logging.getLogger(__name__)

GENERATION_HORIZON_DAYS = 35
UPCOMING_HORIZON_DAYS = 30
FOLLOWUP_OVERDUE_DAYS = 2


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def compute_due_dates_in_window(
    *,
    frequency: str,
    day_of_month: int | None,
    weekday: int | None,
    start_date: datetime.date,
    end_date: datetime.date | None,
    window_start: datetime.date,
    window_end: datetime.date,
) -> list[datetime.date]:
    """Compute sorted due dates within [window_start, window_end] respecting schedule bounds."""
    eff_start = max(start_date, window_start)
    eff_end = min(end_date, window_end) if end_date is not None else window_end
    if eff_end < eff_start:
        return []

    dates: list[datetime.date] = []
    if frequency == "weekly":
        if weekday is None or not (0 <= weekday <= 6):
            return []
        offset = (weekday - eff_start.weekday()) % 7
        current = eff_start + datetime.timedelta(days=offset)
        while current <= eff_end:
            dates.append(current)
            current += datetime.timedelta(days=7)
        return dates

    if frequency == "monthly":
        if day_of_month is None or not (1 <= day_of_month <= 28):
            return []
        year, month = eff_start.year, eff_start.month
        while (year, month) <= (eff_end.year, eff_end.month):
            candidate = datetime.date(year, month, day_of_month)
            if eff_start <= candidate <= eff_end:
                dates.append(candidate)
            if month == 12:
                year += 1
                month = 1
            else:
                month += 1
        return dates

    return []


def classify_recurring_reminder(
    *,
    status: str,
    due_date: datetime.date,
    today: datetime.date,
    reminded_at: datetime.datetime | None,
) -> str | None:
    """Return 'due' on due date (before day +2), 'overdue' at due_date + 2+, else None."""
    if status != "pending":
        return None

    followup_date = due_date + datetime.timedelta(days=FOLLOWUP_OVERDUE_DAYS)
    reminded_ist_date = ist_date_of(reminded_at) if reminded_at is not None else None

    if due_date <= today < followup_date:
        if reminded_ist_date is None or reminded_ist_date < due_date:
            return "due"
        return None

    if today >= followup_date:
        if reminded_ist_date is None or reminded_ist_date < followup_date:
            return "overdue"
        return None

    return None


def build_recurring_reminder_message(
    *,
    name: str,
    from_account_name: str,
    to_account_name: str,
    amount: Decimal,
    due_date: datetime.date,
    reminder_kind: str,
    now_utc: datetime.datetime,
) -> str:
    """Format a Telegram reminder message for a recurring transfer occurrence."""
    heading = (
        "RECURRING TRANSFER DUE"
        if reminder_kind == "due"
        else "RECURRING TRANSFER REMINDER (2+ DAYS OVERDUE)"
    )
    return (
        f"[{heading}] {name}\n"
        f"Transfer: {from_account_name} -> {to_account_name}\n"
        f"Amount: Rs {_q(amount):.2f}\n"
        f"Due Date: {due_date.isoformat()}\n"
        f"Time: {format_ist(now_utc)}\n"
        f"Reminder only. Confirm in the app to record this transfer."
    )


def _validate_recurring_fields(
    db: Session,
    payload: RecurringTransferCreate | RecurringTransferUpdate,
) -> tuple[Decimal, int | None, int | None]:
    amount = _q(payload.amount)
    if amount <= Decimal("0.00"):
        raise ValidationError("Recurring transfer amount must be greater than 0.")

    if payload.from_account_id == payload.to_account_id:
        raise ValidationError("From and to accounts must be different.")

    from_account = db.get(Account, payload.from_account_id)
    if from_account is None:
        raise NotFoundError("Source account not found.")
    if not from_account.is_active:
        raise ValidationError("Source account must be active.")

    to_account = db.get(Account, payload.to_account_id)
    if to_account is None:
        raise NotFoundError("Destination account not found.")
    if not to_account.is_active:
        raise ValidationError("Destination account must be active.")

    if payload.end_date is not None and payload.end_date < payload.start_date:
        raise ValidationError("end_date cannot be before start_date.")

    if payload.frequency == "monthly":
        if payload.day_of_month is None or not (1 <= payload.day_of_month <= 28):
            raise ValidationError("Monthly schedules require day_of_month between 1 and 28.")
        return amount, payload.day_of_month, None

    if payload.frequency == "weekly":
        if payload.weekday is None or not (0 <= payload.weekday <= 6):
            raise ValidationError("Weekly schedules require weekday between 0 (Mon) and 6 (Sun).")
        return amount, None, payload.weekday

    raise ValidationError(f"Unsupported frequency '{payload.frequency}'.")


def _to_recurring_read(rec: RecurringTransfer, *, today: datetime.date) -> RecurringTransferRead:
    next_due: datetime.date | None = None
    if rec.is_active and not rec.is_deleted:
        upcoming_dates = compute_due_dates_in_window(
            frequency=rec.frequency,
            day_of_month=rec.day_of_month,
            weekday=rec.weekday,
            start_date=rec.start_date,
            end_date=rec.end_date,
            window_start=today,
            window_end=today + datetime.timedelta(days=400),
        )
        next_due = upcoming_dates[0] if upcoming_dates else None

    return RecurringTransferRead(
        id=rec.id,
        name=rec.name,
        from_account_id=rec.from_account_id,
        from_account_name=rec.from_account.name,
        to_account_id=rec.to_account_id,
        to_account_name=rec.to_account.name,
        amount=_q(rec.amount),
        frequency=rec.frequency,  # type: ignore[arg-type]
        day_of_month=rec.day_of_month,
        weekday=rec.weekday,
        start_date=rec.start_date,
        end_date=rec.end_date,
        is_active=rec.is_active,
        next_due_date=next_due,
        created_at=rec.created_at,
    )


def _to_occurrence_read(
    occ: RecurringOccurrence,
    *,
    today: datetime.date,
) -> RecurringOccurrenceRead:
    rec = occ.recurring
    tx = occ.transaction
    return RecurringOccurrenceRead(
        id=occ.id,
        recurring_id=occ.recurring_id,
        name=rec.name,
        from_account_id=rec.from_account_id,
        from_account_name=rec.from_account.name,
        to_account_id=rec.to_account_id,
        to_account_name=rec.to_account.name,
        scheduled_amount=_q(rec.amount),
        actual_amount=_q(tx.amount) if tx is not None else None,
        frequency=rec.frequency,  # type: ignore[arg-type]
        due_date=occ.due_date,
        days_until_due=(occ.due_date - today).days,
        is_overdue=occ.status == "pending" and occ.due_date < today,
        status=occ.status,  # type: ignore[arg-type]
        transaction_id=occ.transaction_id,
        transaction_date=tx.date if tx is not None else None,
        resolved_at=occ.resolved_at,
        resolved_at_ist=format_ist(occ.resolved_at),
        reminded_at=occ.reminded_at,
        reminded_at_ist=format_ist(occ.reminded_at),
    )


def generate_pending_occurrences(
    db: Session,
    *,
    today: datetime.date,
    horizon_days: int = GENERATION_HORIZON_DAYS,
    recurring_id: int | None = None,
    commit: bool = True,
) -> int:
    """Idempotently generate pending occurrences for the next horizon_days using unique (recurring_id, due_date)."""
    window_end = today + datetime.timedelta(days=horizon_days)

    stmt = select(RecurringTransfer).where(
        RecurringTransfer.is_active.is_(True),
        RecurringTransfer.is_deleted.is_(False),
    )
    if recurring_id is not None:
        stmt = stmt.where(RecurringTransfer.id == recurring_id)
    schedules = db.execute(stmt.order_by(RecurringTransfer.id.asc())).scalars().all()
    if not schedules:
        return 0

    rec_ids = [s.id for s in schedules]
    existing_rows = db.execute(
        select(RecurringOccurrence.recurring_id, RecurringOccurrence.due_date).where(
            RecurringOccurrence.recurring_id.in_(rec_ids),
            RecurringOccurrence.due_date >= today,
            RecurringOccurrence.due_date <= window_end,
        )
    ).all()
    existing_pairs = set(existing_rows)

    created = 0
    for rec in schedules:
        due_dates = compute_due_dates_in_window(
            frequency=rec.frequency,
            day_of_month=rec.day_of_month,
            weekday=rec.weekday,
            start_date=rec.start_date,
            end_date=rec.end_date,
            window_start=today,
            window_end=window_end,
        )
        for due_dt in due_dates:
            pair = (rec.id, due_dt)
            if pair in existing_pairs:
                continue
            db.add(
                RecurringOccurrence(
                    recurring_id=rec.id,
                    due_date=due_dt,
                    status="pending",
                )
            )
            existing_pairs.add(pair)
            created += 1

    if created > 0:
        if commit:
            db.commit()
        else:
            db.flush()
    return created


def list_recurring_transfers(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> list[RecurringTransferRead]:
    """List non-deleted recurring transfer schedules."""
    today = ist_date_of(now_utc or utc_now_naive())
    rows = (
        db.execute(
            select(RecurringTransfer)
            .options(
                joinedload(RecurringTransfer.from_account),
                joinedload(RecurringTransfer.to_account),
            )
            .where(RecurringTransfer.is_deleted.is_(False))
            .order_by(RecurringTransfer.is_active.desc(), RecurringTransfer.id.asc())
        )
        .scalars()
        .all()
    )
    return [_to_recurring_read(rec, today=today) for rec in rows]


def _load_recurring_or_404(db: Session, recurring_id: int) -> RecurringTransfer:
    rec = db.execute(
        select(RecurringTransfer)
        .options(
            joinedload(RecurringTransfer.from_account),
            joinedload(RecurringTransfer.to_account),
        )
        .where(
            RecurringTransfer.id == recurring_id,
            RecurringTransfer.is_deleted.is_(False),
        )
    ).scalar_one_or_none()
    if rec is None:
        raise NotFoundError("Recurring transfer schedule not found.")
    return rec


def create_recurring_transfer(
    db: Session,
    payload: RecurringTransferCreate,
    *,
    now_utc: datetime.datetime | None = None,
) -> RecurringTransferRead:
    """Create a recurring transfer schedule and generate initial 35-day pending occurrences."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    amount, dom, wkday = _validate_recurring_fields(db, payload)

    rec = RecurringTransfer(
        name=payload.name,
        from_account_id=payload.from_account_id,
        to_account_id=payload.to_account_id,
        amount=amount,
        frequency=payload.frequency,
        day_of_month=dom,
        weekday=wkday,
        start_date=payload.start_date,
        end_date=payload.end_date,
        is_active=payload.is_active,
        is_deleted=False,
    )
    db.add(rec)
    db.flush()
    if rec.is_active:
        generate_pending_occurrences(db, today=today, recurring_id=rec.id, commit=False)
    db.commit()

    loaded = _load_recurring_or_404(db, rec.id)
    return _to_recurring_read(loaded, today=today)


def update_recurring_transfer(
    db: Session,
    recurring_id: int,
    payload: RecurringTransferUpdate,
    *,
    now_utc: datetime.datetime | None = None,
) -> RecurringTransferRead:
    """Update a schedule; regenerate only future/today pending occurrences, never done ones."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    rec = _load_recurring_or_404(db, recurring_id)
    amount, dom, wkday = _validate_recurring_fields(db, payload)

    rec.name = payload.name
    rec.from_account_id = payload.from_account_id
    rec.to_account_id = payload.to_account_id
    rec.amount = amount
    rec.frequency = payload.frequency
    rec.day_of_month = dom
    rec.weekday = wkday
    rec.start_date = payload.start_date
    rec.end_date = payload.end_date
    rec.is_active = payload.is_active

    # Remove only pending occurrences from today onward; never touch done, skipped, or past records
    db.execute(
        delete(RecurringOccurrence).where(
            RecurringOccurrence.recurring_id == rec.id,
            RecurringOccurrence.status == "pending",
            RecurringOccurrence.due_date >= today,
        )
    )
    db.flush()

    if rec.is_active:
        generate_pending_occurrences(db, today=today, recurring_id=rec.id, commit=False)

    db.commit()
    db.expire_all()
    loaded = _load_recurring_or_404(db, recurring_id)
    return _to_recurring_read(loaded, today=today)


def delete_recurring_transfer(
    db: Session,
    recurring_id: int,
    *,
    now_utc: datetime.datetime | None = None,
) -> None:
    """Delete only pending future/today occurrences; preserve done/historical ones."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    rec = _load_recurring_or_404(db, recurring_id)

    db.execute(
        delete(RecurringOccurrence).where(
            RecurringOccurrence.recurring_id == rec.id,
            RecurringOccurrence.status == "pending",
            RecurringOccurrence.due_date >= today,
        )
    )
    db.flush()

    retained_count = db.execute(
        select(func.count(RecurringOccurrence.id)).where(
            RecurringOccurrence.recurring_id == rec.id
        )
    ).scalar_one()

    if retained_count == 0:
        db.delete(rec)
    else:
        rec.is_active = False
        rec.is_deleted = True

    db.commit()


def _load_occurrence_read_or_404(
    db: Session,
    occurrence_id: int,
    *,
    today: datetime.date,
) -> RecurringOccurrenceRead:
    occ = db.execute(
        select(RecurringOccurrence)
        .options(
            joinedload(RecurringOccurrence.recurring).joinedload(RecurringTransfer.from_account),
            joinedload(RecurringOccurrence.recurring).joinedload(RecurringTransfer.to_account),
            joinedload(RecurringOccurrence.transaction),
        )
        .where(RecurringOccurrence.id == occurrence_id)
    ).scalar_one_or_none()
    if occ is None:
        raise NotFoundError("Recurring occurrence not found.")
    return _to_occurrence_read(occ, today=today)


def list_occurrences(
    db: Session,
    *,
    status: str | None = None,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
    now_utc: datetime.datetime | None = None,
) -> list[RecurringOccurrenceRead]:
    """List recurring occurrences with optional status and date-range filters."""
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValidationError("start_date cannot be after end_date.")

    today = ist_date_of(now_utc or utc_now_naive())
    stmt = select(RecurringOccurrence).options(
        joinedload(RecurringOccurrence.recurring).joinedload(RecurringTransfer.from_account),
        joinedload(RecurringOccurrence.recurring).joinedload(RecurringTransfer.to_account),
        joinedload(RecurringOccurrence.transaction),
    )
    if status is not None:
        stmt = stmt.where(RecurringOccurrence.status == status)
    if start_date is not None:
        stmt = stmt.where(RecurringOccurrence.due_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(RecurringOccurrence.due_date <= end_date)

    rows = db.execute(
        stmt.order_by(RecurringOccurrence.due_date.asc(), RecurringOccurrence.id.asc())
    ).scalars().all()
    return [_to_occurrence_read(occ, today=today) for occ in rows]


def mark_occurrence_done(
    db: Session,
    occurrence_id: int,
    payload: RecurringDoneRequest | None = None,
    *,
    now_utc: datetime.datetime | None = None,
) -> RecurringOccurrenceRead:
    """Confirm a pending occurrence by atomically recording a normal transfer transaction."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    occ = db.execute(
        select(RecurringOccurrence)
        .options(joinedload(RecurringOccurrence.recurring))
        .where(RecurringOccurrence.id == occurrence_id)
        .with_for_update()
    ).scalar_one_or_none()
    if occ is None:
        raise NotFoundError("Recurring occurrence not found.")
    if occ.status != "pending":
        raise ValidationError(f"Occurrence is already '{occ.status}'.")

    rec = occ.recurring
    tx_amount = _q(payload.amount) if (payload is not None and payload.amount is not None) else _q(rec.amount)
    tx_date = payload.date if (payload is not None and payload.date is not None) else today

    # Delegates full transfer & balance validation under lock without committing separately
    created_tx = create_transaction(
        db,
        TransactionCreate(
            date=tx_date,
            amount=tx_amount,
            type="transfer",
            account_id=rec.from_account_id,
            to_account_id=rec.to_account_id,
            note=f"Recurring: {rec.name}",
        ),
        auto_commit=False,
    )

    occ.status = "done"
    occ.transaction_id = created_tx.id
    occ.resolved_at = ref_now
    db.commit()

    return _load_occurrence_read_or_404(db, occurrence_id, today=today)


def skip_occurrence(
    db: Session,
    occurrence_id: int,
    *,
    now_utc: datetime.datetime | None = None,
) -> RecurringOccurrenceRead:
    """Mark a pending occurrence as skipped without creating any transaction."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    occ = db.execute(
        select(RecurringOccurrence)
        .where(RecurringOccurrence.id == occurrence_id)
        .with_for_update()
    ).scalar_one_or_none()
    if occ is None:
        raise NotFoundError("Recurring occurrence not found.")
    if occ.status != "pending":
        raise ValidationError(f"Occurrence is already '{occ.status}'.")

    occ.status = "skipped"
    occ.transaction_id = None
    occ.resolved_at = ref_now
    db.commit()

    return _load_occurrence_read_or_404(db, occurrence_id, today=today)


def run_daily_recurring_checks(
    db: Session,
    *,
    reminders_enabled: bool,
    now_utc: datetime.datetime | None = None,
) -> tuple[int, int, int, list[str]]:
    """Generate 35-day pending occurrences and send due / 2-day overdue Telegram reminders."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)

    generated = generate_pending_occurrences(db, today=today, commit=True)
    details: list[str] = []
    if generated > 0:
        details.append(f"Generated {generated} recurring occurrence(s) for next {GENERATION_HORIZON_DAYS} days.")

    reminders_sent = 0
    reminders_failed = 0

    if reminders_enabled:
        pending_rows = (
            db.execute(
                select(RecurringOccurrence)
                .options(
                    joinedload(RecurringOccurrence.recurring).joinedload(
                        RecurringTransfer.from_account
                    ),
                    joinedload(RecurringOccurrence.recurring).joinedload(
                        RecurringTransfer.to_account
                    ),
                )
                .join(RecurringTransfer, RecurringOccurrence.recurring_id == RecurringTransfer.id)
                .where(
                    RecurringOccurrence.status == "pending",
                    RecurringOccurrence.due_date <= today,
                    RecurringTransfer.is_active.is_(True),
                    RecurringTransfer.is_deleted.is_(False),
                )
                .order_by(RecurringOccurrence.due_date.asc(), RecurringOccurrence.id.asc())
            )
            .scalars()
            .all()
        )

        for occ in pending_rows:
            rec = occ.recurring
            kind = classify_recurring_reminder(
                status=occ.status,
                due_date=occ.due_date,
                today=today,
                reminded_at=occ.reminded_at,
            )
            if kind is None:
                continue

            msg = build_recurring_reminder_message(
                name=rec.name,
                from_account_name=rec.from_account.name,
                to_account_name=rec.to_account.name,
                amount=_q(rec.amount),
                due_date=occ.due_date,
                reminder_kind=kind,
                now_utc=ref_now,
            )
            sent_ok, send_detail = send_telegram_message(msg)
            if sent_ok:
                occ.reminded_at = ref_now
                reminders_sent += 1
                details.append(f"Sent recurring {kind} reminder for '{rec.name}' ({occ.due_date}).")
            else:
                reminders_failed += 1
                logger.warning(
                    "Failed to send recurring %s reminder for '%s' (%s): %s",
                    kind,
                    rec.name,
                    occ.due_date,
                    send_detail,
                )
                details.append(
                    f"Recurring {kind} reminder failed for '{rec.name}': {send_detail}"
                )

        db.commit()

    return generated, reminders_sent, reminders_failed, details


def get_dashboard_upcoming(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> DashboardUpcomingRead:
    """Return next 30 days of pending recurring transfers and active goal deadlines sorted by date."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    window_end = today + datetime.timedelta(days=UPCOMING_HORIZON_DAYS)

    items: list[DashboardUpcomingItem] = []

    pending_occs = (
        db.execute(
            select(RecurringOccurrence)
            .options(
                joinedload(RecurringOccurrence.recurring).joinedload(
                    RecurringTransfer.from_account
                ),
                joinedload(RecurringOccurrence.recurring).joinedload(
                    RecurringTransfer.to_account
                ),
            )
            .join(RecurringTransfer, RecurringOccurrence.recurring_id == RecurringTransfer.id)
            .where(
                RecurringOccurrence.status == "pending",
                RecurringOccurrence.due_date >= today,
                RecurringOccurrence.due_date <= window_end,
                RecurringTransfer.is_deleted.is_(False),
            )
            .order_by(RecurringOccurrence.due_date.asc(), RecurringOccurrence.id.asc())
        )
        .scalars()
        .all()
    )

    due_transfers_count = 0
    for occ in pending_occs:
        rec = occ.recurring
        due_transfers_count += 1
        items.append(
            DashboardUpcomingItem(
                kind="recurring_transfer",
                date=occ.due_date,
                days_until=(occ.due_date - today).days,
                title=rec.name,
                subtitle=f"{rec.from_account.name} -> {rec.to_account.name}",
                amount=_q(rec.amount),
                status=occ.status,
                occurrence_id=occ.id,
                goal_id=None,
            )
        )

    goal_reads = goal_services.list_goals(db, now_utc=ref_now)
    goal_deadlines_count = 0
    for goal in goal_reads:
        if goal.status == "active" and today <= goal.deadline <= window_end:
            goal_deadlines_count += 1
            items.append(
                DashboardUpcomingItem(
                    kind="goal_deadline",
                    date=goal.deadline,
                    days_until=goal.days_left,
                    title=goal.name,
                    subtitle=f"Goal: {goal.account_name}",
                    amount=goal.remaining_amount,
                    status=goal.tracking_status,
                    occurrence_id=None,
                    goal_id=goal.id,
                )
            )

    items.sort(
        key=lambda item: (
            item.date,
            0 if item.kind == "recurring_transfer" else 1,
            item.title.lower(),
        )
    )

    return DashboardUpcomingRead(
        window_start=today,
        window_end=window_end,
        due_transfers_count=due_transfers_count,
        goal_deadlines_count=goal_deadlines_count,
        items=items,
    )
