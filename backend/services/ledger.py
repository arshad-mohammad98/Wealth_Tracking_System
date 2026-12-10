"""Business logic for balances, atomic validation, transactions, and reporting."""

import datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from backend.models import Account, Category, StockTrade, Transaction
from backend.schemas import (
    TWO_PLACES,
    AccountRead,
    CategoryExpenseTotal,
    PeriodReportRead,
    SummaryRead,
    TransactionCreate,
    TransactionRead,
)


class ValidationError(Exception):
    """Raised when a domain or accounting rule is violated."""


class NotFoundError(Exception):
    """Raised when a referenced entity does not exist."""


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES)


def _signed_effect_for_account(
    account_id: int,
    tx_account_id: int,
    tx_to_account_id: int | None,
    tx_type: str,
    direction: str | None,
    amount: Decimal,
) -> Decimal:
    amt = _q(amount)
    delta = Decimal("0.00")
    if tx_account_id == account_id:
        if tx_type == "income":
            delta += amt
        elif tx_type in {"expense", "transfer"}:
            delta -= amt
        elif tx_type == "adjustment":
            if direction == "plus":
                delta += amt
            elif direction == "minus":
                delta -= amt
    if tx_type == "transfer" and tx_to_account_id == account_id:
        delta += amt
    return delta


def compute_trade_cash_delta(db: Session, *, lock_rows: bool = False) -> Decimal:
    """Compute net cash impact on Broker Account from all stock trades."""
    stmt = select(
        StockTrade.side,
        StockTrade.quantity,
        StockTrade.price,
        StockTrade.charges,
    )
    if lock_rows:
        stmt = stmt.with_for_update()

    delta = Decimal("0.00")
    for side, quantity, price, charges in db.execute(stmt).all():
        gross = Decimal(quantity) * _q(price)
        fee = _q(charges)
        if side == "buy":
            delta -= gross + fee
        elif side == "sell":
            delta += gross - fee
    return _q(delta)


def compute_account_balances(db: Session) -> dict[int, Decimal]:
    """Compute current cash balance for every account (broker includes stock trade cash)."""
    accounts = db.execute(select(Account)).scalars().all()
    balances: dict[int, Decimal] = {acc.id: _q(acc.opening_balance) for acc in accounts}

    rows = db.execute(
        select(
            Transaction.account_id,
            Transaction.to_account_id,
            Transaction.type,
            Transaction.direction,
            Transaction.amount,
        )
    ).all()

    for account_id, to_account_id, tx_type, direction, amount in rows:
        amt = _q(amount)
        if tx_type == "income":
            balances[account_id] += amt
        elif tx_type == "expense":
            balances[account_id] -= amt
        elif tx_type == "transfer":
            balances[account_id] -= amt
            if to_account_id is not None:
                balances[to_account_id] += amt
        elif tx_type == "adjustment":
            if direction == "plus":
                balances[account_id] += amt
            elif direction == "minus":
                balances[account_id] -= amt

    trade_delta = compute_trade_cash_delta(db, lock_rows=False)
    for acc in accounts:
        if acc.type == "broker":
            balances[acc.id] += trade_delta

    return {acc_id: _q(bal) for acc_id, bal in balances.items()}


def compute_single_account_balance(
    db: Session,
    account: Account,
    *,
    lock_rows: bool = False,
) -> Decimal:
    """Compute one account's current balance, optionally using locking reads."""
    stmt = select(
        Transaction.account_id,
        Transaction.to_account_id,
        Transaction.type,
        Transaction.direction,
        Transaction.amount,
    ).where(
        or_(Transaction.account_id == account.id, Transaction.to_account_id == account.id)
    )
    if lock_rows:
        stmt = stmt.with_for_update()

    balance = _q(account.opening_balance)
    for tx_account_id, tx_to_account_id, tx_type, direction, amount in db.execute(stmt).all():
        balance += _signed_effect_for_account(
            account.id,
            tx_account_id,
            tx_to_account_id,
            tx_type,
            direction,
            amount,
        )

    if account.type == "broker":
        balance += compute_trade_cash_delta(db, lock_rows=lock_rows)

    return _q(balance)


def _lock_accounts(db: Session, account_ids: list[int]) -> dict[int, Account]:
    """Lock specified account rows in ascending ID order to avoid deadlocks."""
    unique_ids = sorted(set(account_ids))
    if not unique_ids:
        return {}
    rows = (
        db.execute(
            select(Account)
            .where(Account.id.in_(unique_ids))
            .order_by(Account.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    return {acc.id: acc for acc in rows}


def get_accounts_with_balances(db: Session) -> list[AccountRead]:
    """Return all active accounts with their current computed balances."""
    accounts = db.execute(
        select(Account).where(Account.is_active.is_(True)).order_by(Account.id.asc())
    ).scalars().all()
    balances = compute_account_balances(db)
    return [
        AccountRead(
            id=acc.id,
            name=acc.name,
            type=acc.type,  # type: ignore[arg-type]
            purpose=acc.purpose,
            opening_balance=_q(acc.opening_balance),
            is_active=acc.is_active,
            current_balance=balances.get(acc.id, _q(acc.opening_balance)),
        )
        for acc in accounts
    ]


def get_summary(db: Session) -> SummaryRead:
    """Return bucket balances, broker cash, holdings valuation, and net worth without double counting."""
    from backend.portfolio_services import compute_holdings_valuation

    accounts = get_accounts_with_balances(db)
    broker_cash = sum(
        (acc.current_balance for acc in accounts if acc.type == "broker"),
        Decimal("0.00"),
    )
    non_broker_cash = sum(
        (acc.current_balance for acc in accounts if acc.type != "broker"),
        Decimal("0.00"),
    )
    holdings_value = compute_holdings_valuation(db)
    total_net_worth = _q(non_broker_cash + broker_cash + holdings_value)

    return SummaryRead(
        accounts=accounts,
        broker_cash=_q(broker_cash),
        holdings_value=_q(holdings_value),
        total_net_worth=total_net_worth,
    )


def list_categories(db: Session, kind: str | None = None) -> list[Category]:
    """Return categories optionally filtered by kind."""
    stmt = select(Category).order_by(Category.kind.asc(), Category.id.asc())
    if kind is not None:
        stmt = stmt.where(Category.kind == kind)
    return list(db.execute(stmt).scalars().all())


def _to_transaction_read(tx: Transaction) -> TransactionRead:
    return TransactionRead(
        id=tx.id,
        date=tx.date,
        amount=_q(tx.amount),
        type=tx.type,  # type: ignore[arg-type]
        direction=tx.direction,  # type: ignore[arg-type]
        account_id=tx.account_id,
        account_name=tx.account.name,
        to_account_id=tx.to_account_id,
        to_account_name=tx.to_account.name if tx.to_account else None,
        category_id=tx.category_id,
        category_name=tx.category.name if tx.category else None,
        note=tx.note,
        created_at=tx.created_at,
    )


def create_transaction(
    db: Session,
    payload: TransactionCreate,
    *,
    auto_commit: bool = True,
) -> TransactionRead:
    """Atomically validate rules, check balance under lock, and insert a transaction."""
    amount = _q(payload.amount)
    if amount <= Decimal("0.00"):
        raise ValidationError("Amount must be greater than 0.")

    if payload.type == "transfer":
        if payload.to_account_id is None:
            raise ValidationError("Transfer requires a destination account (to_account_id).")
        if payload.to_account_id == payload.account_id:
            raise ValidationError("Transfer source and destination accounts must be different.")
        if payload.direction is not None:
            raise ValidationError("Direction is only allowed for adjustment transactions.")
        if payload.category_id is not None:
            raise ValidationError("Transfer transactions cannot have a category.")
    else:
        if payload.to_account_id is not None:
            raise ValidationError(
                f"{payload.type.capitalize()} transactions cannot have a destination account (to_account_id)."
            )

    if payload.type == "adjustment":
        if payload.direction not in {"plus", "minus"}:
            raise ValidationError("Adjustment transactions require direction ('plus' or 'minus').")
        if payload.category_id is not None:
            raise ValidationError("Adjustment transactions cannot have a category.")
    elif payload.type in {"income", "expense"}:
        if payload.direction is not None:
            raise ValidationError("Direction is only allowed for adjustment transactions.")

    lock_ids = [payload.account_id]
    if payload.to_account_id is not None:
        lock_ids.append(payload.to_account_id)

    try:
        locked_accounts = _lock_accounts(db, lock_ids)
        account = locked_accounts.get(payload.account_id)
        if account is None or not account.is_active:
            raise NotFoundError("Account not found.")

        if payload.type == "transfer":
            assert payload.to_account_id is not None
            to_account = locked_accounts.get(payload.to_account_id)
            if to_account is None or not to_account.is_active:
                raise NotFoundError("Destination account not found.")

        if payload.type in {"income", "expense"} and payload.category_id is not None:
            category = db.get(Category, payload.category_id)
            if category is None:
                raise NotFoundError("Category not found.")
            if category.kind != payload.type:
                raise ValidationError(
                    f"Category '{category.name}' ({category.kind}) does not match "
                    f"transaction type '{payload.type}'."
                )

        if payload.type == "expense" and (account.type == "broker" or account.name == "Broker Account"):
            raise ValidationError("Expenses cannot be recorded on the Broker Account.")

        if (
            (payload.type in {"expense", "transfer"} and account.type in {"bank", "cash"})
            or (payload.type == "transfer" and account.type == "broker")
        ):
            current_balance = compute_single_account_balance(db, account, lock_rows=True)
            if current_balance - amount < Decimal("0.00"):
                raise ValidationError(
                    f"Insufficient balance in '{account.name}': "
                    f"available Rs {current_balance:.2f}, attempted Rs {amount:.2f}."
                )

        tx = Transaction(
            date=payload.date,
            amount=amount,
            type=payload.type,
            direction=payload.direction,
            account_id=payload.account_id,
            to_account_id=payload.to_account_id,
            category_id=payload.category_id,
            note=payload.note,
        )
        db.add(tx)
        if auto_commit:
            db.commit()
        else:
            db.flush()
    except Exception:
        db.rollback()
        raise

    created = db.execute(
        select(Transaction)
        .options(
            joinedload(Transaction.account),
            joinedload(Transaction.to_account),
            joinedload(Transaction.category),
        )
        .where(Transaction.id == tx.id)
    ).scalar_one()
    return _to_transaction_read(created)


def list_transactions(
    db: Session,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
    account_id: int | None = None,
    tx_type: str | None = None,
    category_id: int | None = None,
) -> list[TransactionRead]:
    """List transactions matching filters ordered newest first."""
    if start_date and end_date and start_date > end_date:
        raise ValidationError("start_date cannot be after end_date.")

    stmt = (
        select(Transaction)
        .options(
            joinedload(Transaction.account),
            joinedload(Transaction.to_account),
            joinedload(Transaction.category),
        )
        .order_by(Transaction.date.desc(), Transaction.id.desc())
    )

    if start_date is not None:
        stmt = stmt.where(Transaction.date >= start_date)
    if end_date is not None:
        stmt = stmt.where(Transaction.date <= end_date)
    if account_id is not None:
        stmt = stmt.where(
            or_(Transaction.account_id == account_id, Transaction.to_account_id == account_id)
        )
    if tx_type is not None:
        stmt = stmt.where(Transaction.type == tx_type)
    if category_id is not None:
        stmt = stmt.where(Transaction.category_id == category_id)

    rows = db.execute(stmt).scalars().all()
    return [_to_transaction_read(tx) for tx in rows]


def delete_transaction(db: Session, transaction_id: int) -> None:
    """Atomically delete a transaction if doing so keeps all affected balances non-negative."""
    try:
        tx_meta = db.execute(
            select(Transaction.id, Transaction.account_id, Transaction.to_account_id).where(
                Transaction.id == transaction_id
            )
        ).first()
        if tx_meta is None:
            raise NotFoundError("Transaction not found.")

        affected_ids = [tx_meta.account_id]
        if tx_meta.to_account_id is not None:
            affected_ids.append(tx_meta.to_account_id)

        locked_accounts = _lock_accounts(db, affected_ids)
        tx = db.execute(
            select(Transaction).where(Transaction.id == transaction_id).with_for_update()
        ).scalar_one_or_none()
        if tx is None:
            raise NotFoundError("Transaction not found.")

        for acc_id in sorted(set(affected_ids)):
            account = locked_accounts[acc_id]
            current_balance = compute_single_account_balance(db, account, lock_rows=True)
            tx_effect = _signed_effect_for_account(
                acc_id,
                tx.account_id,
                tx.to_account_id,
                tx.type,
                tx.direction,
                tx.amount,
            )
            projected_balance = _q(current_balance - tx_effect)
            if projected_balance < Decimal("0.00"):
                raise ValidationError(
                    f"Cannot delete transaction #{tx.id}: doing so would make "
                    f"'{account.name}' balance negative (Rs {projected_balance:.2f})."
                )

        db.delete(tx)
        db.commit()
    except Exception:
        db.rollback()
        raise


def get_period_report(
    db: Session,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> PeriodReportRead:
    """Aggregate income, expense, net, and expense breakdown per category in a period."""
    if start_date and end_date and start_date > end_date:
        raise ValidationError("start_date cannot be after end_date.")

    stmt = select(Transaction).options(joinedload(Transaction.category))
    if start_date is not None:
        stmt = stmt.where(Transaction.date >= start_date)
    if end_date is not None:
        stmt = stmt.where(Transaction.date <= end_date)

    rows = db.execute(stmt).scalars().all()

    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    by_category: dict[tuple[int | None, str], Decimal] = {}

    for tx in rows:
        amt = _q(tx.amount)
        if tx.type == "income":
            total_income += amt
        elif tx.type == "expense":
            total_expense += amt
            cat_name = tx.category.name if tx.category else "Uncategorized"
            key = (tx.category_id, cat_name)
            by_category[key] = by_category.get(key, Decimal("0.00")) + amt

    expense_items = [
        CategoryExpenseTotal(
            category_id=cat_id,
            category_name=cat_name,
            total=_q(total),
        )
        for (cat_id, cat_name), total in sorted(
            by_category.items(),
            key=lambda item: (-item[1], item[0][1]),
        )
    ]

    return PeriodReportRead(
        start_date=start_date,
        end_date=end_date,
        total_income=_q(total_income),
        total_expense=_q(total_expense),
        net=_q(total_income - total_expense),
        expense_by_category=expense_items,
    )
