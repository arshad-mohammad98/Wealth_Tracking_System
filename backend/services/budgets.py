"""Monthly category budgets, low-balance alerts, status calculations, and Telegram alerts."""

import calendar
import datetime
from decimal import Decimal, ROUND_HALF_UP
import logging
import re

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload

from backend.models import Account, BalanceAlert, Budget, BudgetAlertSent, Category, Transaction
from backend.schemas import (
    TWO_PLACES,
    BalanceAlertCreate,
    BalanceAlertRead,
    BalanceAlertUpdate,
    BudgetCreate,
    BudgetRead,
    BudgetStatusItem,
    BudgetStatusLabel,
    BudgetUpdate,
)
from backend.services.ledger import NotFoundError, ValidationError, compute_account_balances
from backend.services.notify import send_telegram_message
from backend.time_utils import format_ist, ist_date_of, utc_now_naive

logger = logging.getLogger(__name__)

MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
LOW_BALANCE_COOLDOWN_HOURS = 24


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def parse_month_string(
    raw_month: str | None,
    *,
    now_utc: datetime.datetime | None = None,
) -> tuple[str, datetime.date, datetime.date]:
    """Validate YYYY-MM month string (or default to current IST month) and return bounds."""
    ref_now = now_utc or utc_now_naive()
    if raw_month is None or not raw_month.strip():
        month_str = ist_date_of(ref_now).strftime("%Y-%m")
    else:
        month_str = raw_month.strip()
        if not MONTH_PATTERN.fullmatch(month_str):
            raise ValidationError(f"Invalid month '{raw_month}'. Expected YYYY-MM.")

    year_str, month_num_str = month_str.split("-")
    year = int(year_str)
    month_num = int(month_num_str)
    last_day_num = calendar.monthrange(year, month_num)[1]
    start_dt = datetime.date(year, month_num, 1)
    end_dt = datetime.date(year, month_num, last_day_num)
    return month_str, start_dt, end_dt


def classify_budget_status(
    *,
    monthly_limit: Decimal,
    spent: Decimal,
) -> tuple[Decimal, Decimal, BudgetStatusLabel]:
    """Purely compute remaining amount, % used, and OK / WARNING (>=80%) / OVER (>=100%)."""
    limit = _q(monthly_limit)
    spent_q = _q(spent)
    remaining = max(_q(limit - spent_q), Decimal("0.00"))
    pct_used = _q((spent_q / limit) * Decimal("100")) if limit > Decimal("0.00") else Decimal("0.00")

    if limit <= Decimal("0.00"):
        status: BudgetStatusLabel = "OK"
    elif spent_q * Decimal("100") >= limit * Decimal("100"):
        status = "OVER"
    elif spent_q * Decimal("100") >= limit * Decimal("80"):
        status = "WARNING"
    else:
        status = "OK"

    return remaining, pct_used, status


def _to_budget_read(budget: Budget) -> BudgetRead:
    return BudgetRead(
        id=budget.id,
        category_id=budget.category_id,
        category_name=budget.category.name,
        monthly_limit=_q(budget.monthly_limit),
        is_active=budget.is_active,
    )


def list_budgets(db: Session) -> list[BudgetRead]:
    """List all configured category budgets ordered by category name."""
    rows = (
        db.execute(
            select(Budget)
            .options(joinedload(Budget.category))
            .join(Category, Budget.category_id == Category.id)
            .order_by(Category.name.asc(), Budget.id.asc())
        )
        .scalars()
        .all()
    )
    return [_to_budget_read(row) for row in rows]


def create_budget(db: Session, payload: BudgetCreate) -> BudgetRead:
    """Create a monthly limit for an expense category."""
    cat = db.get(Category, payload.category_id)
    if cat is None:
        raise NotFoundError("Category not found.")
    if cat.kind != "expense":
        raise ValidationError("Budgets can only be created for expense categories.")

    existing = db.execute(
        select(Budget).where(Budget.category_id == payload.category_id)
    ).scalar_one_or_none()
    if existing is not None:
        raise ValidationError(f"A budget already exists for category '{cat.name}'.")

    limit = _q(payload.monthly_limit)
    if limit <= Decimal("0.00"):
        raise ValidationError("monthly_limit must be greater than 0.")

    budget = Budget(
        category_id=payload.category_id,
        monthly_limit=limit,
        is_active=payload.is_active,
    )
    db.add(budget)
    db.commit()

    loaded = db.execute(
        select(Budget).options(joinedload(Budget.category)).where(Budget.id == budget.id)
    ).scalar_one()
    return _to_budget_read(loaded)


def update_budget(db: Session, budget_id: int, payload: BudgetUpdate) -> BudgetRead:
    """Update a category budget's monthly limit or active status."""
    budget = db.execute(
        select(Budget).options(joinedload(Budget.category)).where(Budget.id == budget_id)
    ).scalar_one_or_none()
    if budget is None:
        raise NotFoundError("Budget not found.")

    limit = _q(payload.monthly_limit)
    if limit <= Decimal("0.00"):
        raise ValidationError("monthly_limit must be greater than 0.")

    budget.monthly_limit = limit
    budget.is_active = payload.is_active
    db.commit()
    db.refresh(budget)
    loaded = db.execute(
        select(Budget).options(joinedload(Budget.category)).where(Budget.id == budget.id)
    ).scalar_one()
    return _to_budget_read(loaded)


def delete_budget(db: Session, budget_id: int) -> None:
    """Delete a category budget and its alert history."""
    budget = db.get(Budget, budget_id)
    if budget is None:
        raise NotFoundError("Budget not found.")
    db.execute(delete(BudgetAlertSent).where(BudgetAlertSent.budget_id == budget_id))
    db.delete(budget)
    db.commit()


def get_budgets_status(
    db: Session,
    *,
    month: str | None = None,
    active_only: bool = True,
    now_utc: datetime.datetime | None = None,
) -> list[BudgetStatusItem]:
    """Compute spent (expense transactions only), remaining, % used, and status per category."""
    month_str, start_dt, end_dt = parse_month_string(month, now_utc=now_utc)

    stmt = (
        select(Budget)
        .options(joinedload(Budget.category))
        .join(Category, Budget.category_id == Category.id)
        .order_by(Category.name.asc(), Budget.id.asc())
    )
    if active_only:
        stmt = stmt.where(Budget.is_active.is_(True))
    budgets = db.execute(stmt).scalars().all()
    if not budgets:
        return []

    spent_rows = db.execute(
        select(Transaction.category_id, func.coalesce(func.sum(Transaction.amount), 0))
        .where(
            Transaction.type == "expense",
            Transaction.category_id.is_not(None),
            Transaction.date >= start_dt,
            Transaction.date <= end_dt,
        )
        .group_by(Transaction.category_id)
    ).all()
    spent_by_cat = {cat_id: _q(Decimal(total)) for cat_id, total in spent_rows if cat_id is not None}

    items: list[BudgetStatusItem] = []
    for b in budgets:
        spent = spent_by_cat.get(b.category_id, Decimal("0.00"))
        limit = _q(b.monthly_limit)
        remaining, pct_used, status_label = classify_budget_status(
            monthly_limit=limit,
            spent=spent,
        )
        items.append(
            BudgetStatusItem(
                budget_id=b.id,
                category_id=b.category_id,
                category_name=b.category.name,
                month=month_str,
                monthly_limit=limit,
                spent=spent,
                remaining=remaining,
                pct_used=pct_used,
                status=status_label,
            )
        )
    return items


def _to_balance_alert_read(
    alert: BalanceAlert,
    *,
    balances: dict[int, Decimal],
) -> BalanceAlertRead:
    cur_bal = _q(balances.get(alert.account_id, Decimal("0.00")))
    min_bal = _q(alert.min_balance)
    return BalanceAlertRead(
        id=alert.id,
        account_id=alert.account_id,
        account_name=alert.account.name,
        min_balance=min_bal,
        current_balance=cur_bal,
        is_below_min=cur_bal < min_bal,
        is_active=alert.is_active,
        last_alerted_at=alert.last_alerted_at,
        last_alerted_at_ist=format_ist(alert.last_alerted_at),
    )


def list_balance_alerts(db: Session) -> list[BalanceAlertRead]:
    """List low-balance alert configurations with live account balances."""
    alerts = (
        db.execute(
            select(BalanceAlert)
            .options(joinedload(BalanceAlert.account))
            .order_by(BalanceAlert.account_id.asc(), BalanceAlert.id.asc())
        )
        .scalars()
        .all()
    )
    balances = compute_account_balances(db) if alerts else {}
    return [_to_balance_alert_read(row, balances=balances) for row in alerts]


def create_balance_alert(db: Session, payload: BalanceAlertCreate) -> BalanceAlertRead:
    """Configure a minimum balance alert threshold for an active bucket."""
    account = db.get(Account, payload.account_id)
    if account is None:
        raise NotFoundError("Account not found.")
    if not account.is_active:
        raise ValidationError("Account must be active.")

    existing = db.execute(
        select(BalanceAlert).where(BalanceAlert.account_id == payload.account_id)
    ).scalar_one_or_none()
    if existing is not None:
        raise ValidationError(f"A low-balance alert already exists for '{account.name}'.")

    min_bal = _q(payload.min_balance)
    if min_bal < Decimal("0.00"):
        raise ValidationError("min_balance cannot be negative.")

    row = BalanceAlert(
        account_id=payload.account_id,
        min_balance=min_bal,
        is_active=payload.is_active,
        last_alerted_at=None,
    )
    db.add(row)
    db.commit()

    loaded = db.execute(
        select(BalanceAlert).options(joinedload(BalanceAlert.account)).where(BalanceAlert.id == row.id)
    ).scalar_one()
    balances = compute_account_balances(db)
    return _to_balance_alert_read(loaded, balances=balances)


def update_balance_alert(
    db: Session,
    alert_id: int,
    payload: BalanceAlertUpdate,
) -> BalanceAlertRead:
    """Update minimum balance threshold or active status for a bucket alert."""
    row = db.execute(
        select(BalanceAlert)
        .options(joinedload(BalanceAlert.account))
        .where(BalanceAlert.id == alert_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Balance alert not found.")

    min_bal = _q(payload.min_balance)
    if min_bal < Decimal("0.00"):
        raise ValidationError("min_balance cannot be negative.")

    row.min_balance = min_bal
    row.is_active = payload.is_active
    db.commit()
    db.refresh(row)
    loaded = db.execute(
        select(BalanceAlert).options(joinedload(BalanceAlert.account)).where(BalanceAlert.id == row.id)
    ).scalar_one()
    balances = compute_account_balances(db)
    return _to_balance_alert_read(loaded, balances=balances)


def delete_balance_alert(db: Session, alert_id: int) -> None:
    """Delete a bucket low-balance alert."""
    row = db.get(BalanceAlert, alert_id)
    if row is None:
        raise NotFoundError("Balance alert not found.")
    db.delete(row)
    db.commit()


def check_and_dispatch_budget_and_balance_alerts(
    db: Session,
    *,
    budget_alerts_enabled: bool,
    target_month: str | None = None,
    category_id: int | None = None,
    account_id: int | None = None,
    now_utc: datetime.datetime | None = None,
) -> tuple[int, int, list[str]]:
    """Evaluate active budgets & low-balance thresholds and dispatch non-crashing Telegram alerts."""
    ref_now = now_utc or utc_now_naive()
    month_str, _, _ = parse_month_string(target_month, now_utc=ref_now)
    sent_count = 0
    failed_count = 0
    details: list[str] = []

    if budget_alerts_enabled:
        status_items = get_budgets_status(db, month=month_str, active_only=True, now_utc=ref_now)
        if category_id is not None:
            status_items = [item for item in status_items if item.category_id == category_id]

        if status_items:
            sent_rows = set(
                db.execute(
                    select(BudgetAlertSent.budget_id, BudgetAlertSent.level).where(
                        BudgetAlertSent.month == month_str
                    )
                ).all()
            )
            for item in status_items:
                if item.status == "OVER":
                    level = 100
                    heading = f"BUDGET OVER LIMIT ({month_str})"
                elif item.status == "WARNING":
                    level = 80
                    heading = f"BUDGET WARNING 80% ({month_str})"
                else:
                    continue

                if (item.budget_id, level) in sent_rows:
                    continue

                msg = (
                    f"[{heading}] {item.category_name}\n"
                    f"Spent: Rs {item.spent:.2f} / Limit: Rs {item.monthly_limit:.2f} "
                    f"({item.pct_used:.2f}% used)\n"
                    f"Remaining: Rs {item.remaining:.2f}\n"
                    f"Time: {format_ist(ref_now)}\n"
                    f"Budget alert only."
                )
                sent_ok, send_detail = send_telegram_message(msg)
                if sent_ok:
                    db.add(
                        BudgetAlertSent(
                            budget_id=item.budget_id,
                            month=month_str,
                            level=level,
                            sent_at=ref_now,
                        )
                    )
                    sent_rows.add((item.budget_id, level))
                    sent_count += 1
                    details.append(
                        f"Sent {level}% budget alert for '{item.category_name}' ({month_str})."
                    )
                else:
                    failed_count += 1
                    logger.warning(
                        "Failed to send %s%% budget alert for '%s' (%s): %s",
                        level,
                        item.category_name,
                        month_str,
                        send_detail,
                    )
                    details.append(
                        f"Budget {level}% alert failed for '{item.category_name}': {send_detail}"
                    )

    alert_stmt = (
        select(BalanceAlert)
        .options(joinedload(BalanceAlert.account))
        .where(BalanceAlert.is_active.is_(True))
    )
    if account_id is not None:
        alert_stmt = alert_stmt.where(BalanceAlert.account_id == account_id)
    balance_alerts = db.execute(alert_stmt.order_by(BalanceAlert.id.asc())).scalars().all()

    if balance_alerts:
        balances = compute_account_balances(db)
        cooldown = datetime.timedelta(hours=LOW_BALANCE_COOLDOWN_HOURS)
        for alert in balance_alerts:
            cur_bal = _q(balances.get(alert.account_id, Decimal("0.00")))
            min_bal = _q(alert.min_balance)
            if cur_bal >= min_bal:
                continue

            if alert.last_alerted_at is not None and (ref_now - alert.last_alerted_at) < cooldown:
                continue

            msg = (
                f"[LOW BALANCE ALERT] {alert.account.name}\n"
                f"Current Balance: Rs {cur_bal:.2f}\n"
                f"Minimum Balance: Rs {min_bal:.2f}\n"
                f"Time: {format_ist(ref_now)}\n"
                f"Alert only."
            )
            sent_ok, send_detail = send_telegram_message(msg)
            if sent_ok:
                alert.last_alerted_at = ref_now
                sent_count += 1
                details.append(f"Sent low-balance alert for '{alert.account.name}'.")
            else:
                failed_count += 1
                logger.warning(
                    "Failed to send low-balance alert for '%s': %s",
                    alert.account.name,
                    send_detail,
                )
                details.append(
                    f"Low-balance alert failed for '{alert.account.name}': {send_detail}"
                )

    db.commit()
    return sent_count, failed_count, details
