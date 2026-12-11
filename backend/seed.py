"""Initial seed data for accounts, categories, and default settings."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Account, Category, Setting

SEED_ACCOUNTS: list[dict[str, object]] = [
    {
        "name": "Bank A",
        "type": "bank",
        "purpose": "Broker funding only",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
    {
        "name": "Bank B",
        "type": "bank",
        "purpose": "Daily expenses",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
    {
        "name": "Bank C",
        "type": "bank",
        "purpose": "Emergency fund",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
    {
        "name": "Broker Account",
        "type": "broker",
        "purpose": "Stocks",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
    {
        "name": "Cash Reserve",
        "type": "cash",
        "purpose": "Physical backup cash at home",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
    {
        "name": "Petty Cash",
        "type": "cash",
        "purpose": "Everyday cash on hand",
        "opening_balance": Decimal("0.00"),
        "is_active": True,
    },
]

EXPENSE_CATEGORIES = [
    "Food",
    "Transport",
    "Bills",
    "Shopping",
    "Health",
    "Entertainment",
    "Education",
    "Other",
]

INCOME_CATEGORIES = [
    "Salary",
    "Other Income",
]

DEFAULT_SETTINGS: dict[str, str] = {
    "portfolio_budget": "3000.00",
    "drift_threshold": "5.00",
    "monitor_interval_minutes": "5",
    "monitoring_paused": "false",
    "goal_reminders_enabled": "true",
    "recurring_reminders_enabled": "true",
    "min_trade_value": "500.00",
    "estimated_charges_pct": "0.50",
    "budget_alerts_enabled": "true",
    "emergency_target_months": "6",
    "emergency_lookback_months": "3",
    "emergency_account_ids": "",
    "emergency_manual_monthly_expense": "",
}


def seed_data(db: Session) -> None:
    """Populate initial accounts, categories, and default settings if missing."""
    changed = False

    has_accounts = db.execute(select(Account.id).limit(1)).first() is not None
    if not has_accounts:
        db.add_all(Account(**item) for item in SEED_ACCOUNTS)
        changed = True

    has_categories = db.execute(select(Category.id).limit(1)).first() is not None
    if not has_categories:
        categories = [Category(name=name, kind="expense") for name in EXPENSE_CATEGORIES]
        categories.extend(Category(name=name, kind="income") for name in INCOME_CATEGORIES)
        db.add_all(categories)
        changed = True

    for key, default_val in DEFAULT_SETTINGS.items():
        if db.get(Setting, key) is None:
            db.add(Setting(key=key, value=default_val))
            changed = True

    if changed:
        db.commit()
