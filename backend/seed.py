"""Initial seed data for accounts and categories."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Account, Category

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


def seed_data(db: Session) -> None:
    """Populate initial accounts and categories once when tables are empty."""
    has_accounts = db.execute(select(Account.id).limit(1)).first() is not None
    if not has_accounts:
        db.add_all(Account(**item) for item in SEED_ACCOUNTS)

    has_categories = db.execute(select(Category.id).limit(1)).first() is not None
    if not has_categories:
        categories = [Category(name=name, kind="expense") for name in EXPENSE_CATEGORIES]
        categories.extend(Category(name=name, kind="income") for name in INCOME_CATEGORIES)
        db.add_all(categories)

    if not has_accounts or not has_categories:
        db.commit()
