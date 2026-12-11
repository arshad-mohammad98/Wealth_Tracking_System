"""SQLAlchemy ORM models for the Wealth_Tracking_System money tracker, portfolio, and goals."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.time_utils import utc_now_naive

MYSQL_TABLE_ARGS: dict[str, str] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


class Account(Base):
    """Represents a financial bucket (bank, broker, or physical cash)."""

    __tablename__ = "accounts"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    purpose: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    opening_balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Category(Base):
    """Represents an income or expense transaction category."""

    __tablename__ = "categories"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)


class Transaction(Base):
    """Represents a ledger entry: income, expense, transfer, or adjustment."""

    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_transactions_date", "date"),
        Index("ix_transactions_account_id", "account_id"),
        Index("ix_transactions_type", "type"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    direction: Mapped[str | None] = mapped_column(String(10), nullable=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    to_account: Mapped[Account | None] = relationship(foreign_keys=[to_account_id])
    category: Mapped[Category | None] = relationship(foreign_keys=[category_id])


class Stock(Base):
    """Represents a tracked equity instrument and its target portfolio allocation."""

    __tablename__ = "stocks"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    yahoo_symbol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    risk_tier: Mapped[str] = mapped_column(String(20), nullable=False)
    target_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    current_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    highest_price_since_buy: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    price_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class StockTrade(Base):
    """Represents a manual buy or sell trade for a tracked stock."""

    __tablename__ = "stock_trades"
    __table_args__ = (
        Index("ix_stock_trades_stock_id", "stock_id"),
        Index("ix_stock_trades_trade_date", "trade_date"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    charges: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    stock: Mapped[Stock] = relationship(foreign_keys=[stock_id])


class StopLossRule(Base):
    """Stop-loss, trailing stop, and profit-target alerting rule per stock."""

    __tablename__ = "stop_loss_rules"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), unique=True, nullable=False)
    stop_loss_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    trailing_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    profit_target_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cooldown_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    last_alerted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    stock: Mapped[Stock] = relationship(foreign_keys=[stock_id])


class PriceHistory(Base):
    """Historical fetched prices per stock."""

    __tablename__ = "price_history"
    __table_args__ = (
        Index("ix_price_history_stock_fetched", "stock_id", "fetched_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    stock: Mapped[Stock] = relationship(foreign_keys=[stock_id])


class AlertLog(Base):
    """Audit log of all rule and price monitoring alert attempts."""

    __tablename__ = "alerts_log"
    __table_args__ = (
        Index("ix_alerts_log_stock_created", "stock_id", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)
    trigger_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    reference_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    change_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    sent_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    stock: Mapped[Stock] = relationship(foreign_keys=[stock_id])


class Goal(Base):
    """Represents a savings or bucket balance goal with a target deadline."""

    __tablename__ = "goals"
    __table_args__ = (
        Index("ix_goals_status_priority_deadline", "status", "priority", "deadline"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    deadline: Mapped[date] = mapped_column(Date, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    account: Mapped[Account] = relationship(foreign_keys=[account_id])


class GoalReminderSent(Base):
    """Tracks once-per-type deadline/missed reminders sent for each goal."""

    __tablename__ = "goal_reminders_sent"
    __table_args__ = (
        UniqueConstraint("goal_id", "reminder_type", name="uq_goal_reminder_type"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    goal_id: Mapped[int] = mapped_column(
        ForeignKey("goals.id", ondelete="CASCADE"), nullable=False
    )
    reminder_type: Mapped[str] = mapped_column(String(16), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    goal: Mapped[Goal] = relationship(foreign_keys=[goal_id])


class RecurringTransfer(Base):
    """Represents a recurring bucket-to-bucket transfer reminder schedule."""

    __tablename__ = "recurring_transfers"
    __table_args__ = (
        Index("ix_recurring_transfers_active_dates", "is_active", "start_date", "end_date"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    from_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    to_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    day_of_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    from_account: Mapped[Account] = relationship(foreign_keys=[from_account_id])
    to_account: Mapped[Account] = relationship(foreign_keys=[to_account_id])


class RecurringOccurrence(Base):
    """Represents one scheduled due date generated from a recurring transfer reminder."""

    __tablename__ = "recurring_occurrences"
    __table_args__ = (
        UniqueConstraint("recurring_id", "due_date", name="uq_recurring_occurrence_date"),
        Index("ix_recurring_occurrences_status_due", "status", "due_date"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recurring_id: Mapped[int] = mapped_column(
        ForeignKey("recurring_transfers.id", ondelete="CASCADE"), nullable=False
    )
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    recurring: Mapped[RecurringTransfer] = relationship(foreign_keys=[recurring_id])
    transaction: Mapped["Transaction | None"] = relationship(foreign_keys=[transaction_id])


class Budget(Base):
    """Represents a monthly spending limit for an expense category."""

    __tablename__ = "budgets"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id"), unique=True, nullable=False
    )
    monthly_limit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    category: Mapped[Category] = relationship(foreign_keys=[category_id])


class BalanceAlert(Base):
    """Represents a low-balance alert threshold configured for an account bucket."""

    __tablename__ = "balance_alerts"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id"), unique=True, nullable=False
    )
    min_balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_alerted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped[Account] = relationship(foreign_keys=[account_id])


class BudgetAlertSent(Base):
    """Tracks once-per-month-per-level (80 / 100) Telegram alerts sent for budgets."""

    __tablename__ = "budget_alerts_sent"
    __table_args__ = (
        UniqueConstraint("budget_id", "month", "level", name="uq_budget_alert_month_level"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    budget_id: Mapped[int] = mapped_column(
        ForeignKey("budgets.id", ondelete="CASCADE"), nullable=False
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )

    budget: Mapped[Budget] = relationship(foreign_keys=[budget_id])


class NetWorthSnapshot(Base):
    """Daily net worth breakdown snapshot (bank, cash, broker cash, holdings, total)."""

    __tablename__ = "net_worth_snapshots"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_date: Mapped[date] = mapped_column(Date, unique=True, nullable=False)
    bank_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    cash_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    broker_cash: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    holdings_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive
    )


class Setting(Base):
    """Key/value application configuration."""

    __tablename__ = "settings"
    __table_args__ = MYSQL_TABLE_ARGS

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive
    )
