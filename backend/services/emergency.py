"""Emergency fund calculations (pure functions), settings management, and goal creation."""

import datetime
from decimal import Decimal, ROUND_HALF_UP
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Account, Setting, Transaction
from backend.schemas import (
    TWO_PLACES,
    EmergencyFundRead,
    EmergencyFundSettingsRead,
    EmergencyFundSettingsUpdate,
    EmergencyGoalCreateRequest,
    GoalCreate,
    GoalRead,
)
from backend.seed import DEFAULT_SETTINGS
from backend.services import goals as goal_services
from backend.services.ledger import NotFoundError, ValidationError, compute_account_balances
from backend.time_utils import ist_date_of, utc_now_naive


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def calculate_average_monthly_expense(
    expense_rows: list[tuple[datetime.date, Decimal]],
    *,
    lookback_months: int,
    today: datetime.date,
) -> Decimal | None:
    """Compute average monthly expense over lookback_months*30 days, scaling shorter histories."""
    eligible = [(d, _q(amt)) for d, amt in expense_rows if d <= today and _q(amt) > Decimal("0.00")]
    if not eligible:
        return None

    lookback_days = max(1, lookback_months) * 30
    lookback_start = today - datetime.timedelta(days=lookback_days - 1)
    earliest_expense_date = min(d for d, _ in eligible)

    window_total = sum((amt for d, amt in eligible if d >= lookback_start), Decimal("0.00"))
    if window_total <= Decimal("0.00"):
        return None

    if earliest_expense_date <= lookback_start:
        effective_months = Decimal(lookback_months)
    else:
        actual_days = max((today - earliest_expense_date).days + 1, 1)
        actual_days = min(actual_days, lookback_days)
        effective_months = Decimal(actual_days) / Decimal("30")

    return _q(window_total / effective_months)


def compute_emergency_fund_metrics(
    *,
    target_months: int,
    lookback_months: int,
    account_ids: list[int],
    account_names: list[str],
    current_amount: Decimal,
    calculated_avg_monthly: Decimal | None,
    manual_monthly_expense: Decimal | None,
) -> EmergencyFundRead:
    """Pure computation of target, shortfall, months covered, progress %, and Safe/Building/Low."""
    cur_q = _q(current_amount)
    manual_q = _q(manual_monthly_expense) if manual_monthly_expense is not None else None

    if manual_q is not None and manual_q > Decimal("0.00"):
        avg_monthly = manual_q
        expense_source = "manual_override"
    elif calculated_avg_monthly is not None and calculated_avg_monthly > Decimal("0.00"):
        avg_monthly = _q(calculated_avg_monthly)
        expense_source = "calculated"
    else:
        return EmergencyFundRead(
            has_enough_data=False,
            message="not enough data",
            expense_source="none",
            target_months=target_months,
            lookback_months=lookback_months,
            manual_monthly_expense=manual_q,
            account_ids=account_ids,
            account_names=account_names,
            avg_monthly_expense=None,
            target_amount=None,
            current_amount=cur_q,
            shortfall=None,
            months_covered=None,
            progress_pct=None,
            status="not enough data",
        )

    target_amount = _q(avg_monthly * Decimal(target_months))
    shortfall = max(_q(target_amount - cur_q), Decimal("0.00"))
    months_covered = _q(cur_q / avg_monthly)
    progress_pct = _q(
        min(max((cur_q / target_amount) * Decimal("100"), Decimal("0.00")), Decimal("100.00"))
    )

    if cur_q >= target_amount:
        status_label = "Safe"
    elif cur_q * Decimal("2") >= target_amount:
        status_label = "Building"
    else:
        status_label = "Low"

    return EmergencyFundRead(
        has_enough_data=True,
        message=None,
        expense_source=expense_source,  # type: ignore[arg-type]
        target_months=target_months,
        lookback_months=lookback_months,
        manual_monthly_expense=manual_q,
        account_ids=account_ids,
        account_names=account_names,
        avg_monthly_expense=avg_monthly,
        target_amount=target_amount,
        current_amount=cur_q,
        shortfall=shortfall,
        months_covered=months_covered,
        progress_pct=progress_pct,
        status=status_label,
    )


def _upsert_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def _resolve_emergency_accounts(db: Session, raw_ids: str) -> list[Account]:
    active_accounts = (
        db.execute(select(Account).where(Account.is_active.is_(True)).order_by(Account.id.asc()))
        .scalars()
        .all()
    )
    by_id = {acc.id: acc for acc in active_accounts}

    selected_ids: list[int] = []
    cleaned = raw_ids.strip()
    if cleaned:
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                selected_ids = [int(x) for x in parsed if int(x) in by_id]
        except Exception:
            selected_ids = []

    if selected_ids:
        return [by_id[acc_id] for acc_id in selected_ids]

    bank_c = [acc for acc in active_accounts if acc.name == "Bank C"]
    if bank_c:
        return bank_c
    return active_accounts[:1]


def get_emergency_fund_settings(db: Session) -> EmergencyFundSettingsRead:
    """Read emergency fund configuration from the settings table."""
    target_row = db.get(Setting, "emergency_target_months")
    lookback_row = db.get(Setting, "emergency_lookback_months")
    acc_ids_row = db.get(Setting, "emergency_account_ids")
    manual_row = db.get(Setting, "emergency_manual_monthly_expense")

    target_months = int(
        target_row.value if target_row and target_row.value else DEFAULT_SETTINGS["emergency_target_months"]
    )
    lookback_months = int(
        lookback_row.value if lookback_row and lookback_row.value else DEFAULT_SETTINGS["emergency_lookback_months"]
    )
    selected_accounts = _resolve_emergency_accounts(
        db,
        acc_ids_row.value if acc_ids_row else DEFAULT_SETTINGS["emergency_account_ids"],
    )

    manual_val: Decimal | None = None
    if manual_row and manual_row.value.strip():
        manual_val = _q(Decimal(manual_row.value.strip()))

    return EmergencyFundSettingsRead(
        target_months=target_months,
        lookback_months=lookback_months,
        account_ids=[acc.id for acc in selected_accounts],
        account_names=[acc.name for acc in selected_accounts],
        manual_monthly_expense=manual_val,
    )


def update_emergency_fund_settings(
    db: Session,
    payload: EmergencyFundSettingsUpdate,
) -> EmergencyFundSettingsRead:
    """Validate and persist emergency fund settings."""
    if payload.target_months is not None:
        _upsert_setting(db, "emergency_target_months", str(payload.target_months))

    if payload.lookback_months is not None:
        _upsert_setting(db, "emergency_lookback_months", str(payload.lookback_months))

    if payload.account_ids is not None:
        unique_ids = sorted(set(payload.account_ids))
        if not unique_ids:
            raise ValidationError("Select at least one active account for the emergency fund.")
        rows = db.execute(
            select(Account).where(Account.id.in_(unique_ids), Account.is_active.is_(True))
        ).scalars().all()
        if len(rows) != len(unique_ids):
            raise ValidationError("All selected emergency fund accounts must exist and be active.")
        _upsert_setting(db, "emergency_account_ids", json.dumps(unique_ids))

    if payload.clear_manual_override or (
        "manual_monthly_expense" in payload.model_fields_set
        and payload.manual_monthly_expense is None
    ):
        _upsert_setting(db, "emergency_manual_monthly_expense", "")
    elif payload.manual_monthly_expense is not None:
        _upsert_setting(
            db,
            "emergency_manual_monthly_expense",
            f"{_q(payload.manual_monthly_expense):.2f}",
        )

    db.commit()
    return get_emergency_fund_settings(db)


def get_emergency_fund_status(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> EmergencyFundRead:
    """Compute live emergency fund target, current balance, months covered, shortfall, and status."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    settings = get_emergency_fund_settings(db)

    balances = compute_account_balances(db)
    current_amount = _q(
        sum((balances.get(acc_id, Decimal("0.00")) for acc_id in settings.account_ids), Decimal("0.00"))
    )

    expense_rows = db.execute(
        select(Transaction.date, Transaction.amount)
        .where(Transaction.type == "expense", Transaction.date <= today)
        .order_by(Transaction.date.asc())
    ).all()

    calculated_avg = calculate_average_monthly_expense(
        [(d, _q(amt)) for d, amt in expense_rows],
        lookback_months=settings.lookback_months,
        today=today,
    )

    return compute_emergency_fund_metrics(
        target_months=settings.target_months,
        lookback_months=settings.lookback_months,
        account_ids=settings.account_ids,
        account_names=settings.account_names,
        current_amount=current_amount,
        calculated_avg_monthly=calculated_avg,
        manual_monthly_expense=settings.manual_monthly_expense,
    )


def create_emergency_fund_goal(
    db: Session,
    payload: EmergencyGoalCreateRequest | None = None,
    *,
    now_utc: datetime.datetime | None = None,
) -> GoalRead:
    """Create a Goal on Bank C using the calculated emergency fund target amount."""
    ref_now = now_utc or utc_now_naive()
    today = ist_date_of(ref_now)
    ef = get_emergency_fund_status(db, now_utc=ref_now)
    if not ef.has_enough_data or ef.target_amount is None or ef.target_amount <= Decimal("0.00"):
        raise ValidationError(
            "Not enough expense data (or manual monthly expense override) to create an emergency fund goal."
        )

    bank_c = db.execute(
        select(Account).where(Account.name == "Bank C", Account.is_active.is_(True))
    ).scalar_one_or_none()
    if bank_c is None:
        raise NotFoundError("Active 'Bank C' account not found.")

    goal_name = (
        payload.name.strip()
        if (payload is not None and payload.name and payload.name.strip())
        else "Emergency Fund Target"
    )
    default_deadline = today + datetime.timedelta(days=max(30, ef.target_months * 30))
    deadline = payload.deadline if (payload is not None and payload.deadline is not None) else default_deadline
    priority = payload.priority if payload is not None else 1

    return goal_services.create_goal(
        db,
        GoalCreate(
            name=goal_name,
            account_id=bank_c.id,
            target_amount=ef.target_amount,
            start_date=today,
            deadline=deadline,
            priority=priority,
        ),
        now_utc=ref_now,
    )
