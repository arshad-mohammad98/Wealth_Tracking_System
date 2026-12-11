"""Pydantic schemas for request validation and API responses."""

import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AccountType = Literal["bank", "broker", "cash"]
CategoryKind = Literal["income", "expense"]
TransactionType = Literal["income", "expense", "transfer", "adjustment"]
AdjustmentDirection = Literal["plus", "minus"]
RiskTier = Literal["safe", "moderate", "high"]
TradeSide = Literal["buy", "sell"]
RuleType = Literal["stop_loss", "trailing", "profit_target", "price_stale", "fetch_error"]
RuleStatus = Literal["OK", "NEAR", "TRIGGERED", "INACTIVE", "NO_HOLDING", "NO_PRICE"]
PriceFreshness = Literal["FRESH", "STALE", "MISSING"]
GoalStoredStatus = Literal["active", "completed", "missed", "cancelled"]
GoalTrackingStatus = Literal["ahead", "on_track", "behind", "completed", "missed", "cancelled"]
GoalReminderType = Literal["d30", "d7", "d0", "missed"]
RecurringFrequency = Literal["monthly", "weekly"]
RecurringOccurrenceStatus = Literal["pending", "done", "skipped"]
UpcomingItemKind = Literal["recurring_transfer", "goal_deadline"]
RebalanceAction = Literal["BUY", "SELL", "HOLD"]
BudgetStatusLabel = Literal["OK", "WARNING", "OVER"]

TWO_PLACES = Decimal("0.01")


def _validate_decimal_scale(value: Decimal, *, field_label: str, allow_zero: bool) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"{field_label} must be a finite number.")
    if allow_zero:
        if value < Decimal("0"):
            raise ValueError(f"{field_label} must be 0 or greater.")
    else:
        if value <= Decimal("0"):
            raise ValueError(f"{field_label} must be greater than 0.")
    quantized = value.quantize(TWO_PLACES)
    if quantized != value:
        raise ValueError(f"{field_label} must have at most 2 decimal places.")
    return quantized


class AccountRead(BaseModel):
    """Account representation including computed current balance."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    type: AccountType
    purpose: str
    opening_balance: Decimal
    is_active: bool
    current_balance: Decimal


class SummaryRead(BaseModel):
    """Bucket balances, broker cash, stock holdings value, and total net worth."""

    accounts: list[AccountRead]
    broker_cash: Decimal
    holdings_value: Decimal
    total_net_worth: Decimal


class CategoryRead(BaseModel):
    """Category representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: CategoryKind


class TransactionCreate(BaseModel):
    """Request body for recording a transaction."""

    date: datetime.date = Field(default_factory=datetime.date.today)
    amount: Decimal = Field(gt=Decimal("0"))
    type: TransactionType
    direction: AdjustmentDirection | None = None
    account_id: int
    to_account_id: int | None = None
    category_id: int | None = None
    note: str | None = None

    @field_validator("amount")
    @classmethod
    def validate_amount_precision(cls, value: Decimal) -> Decimal:
        """Ensure amount is strictly positive and has at most 2 decimal places."""
        return _validate_decimal_scale(value, field_label="Amount", allow_zero=False)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        """Trim blank notes to None."""
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class TransactionRead(BaseModel):
    """Transaction response payload with account and category names."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    date: datetime.date
    amount: Decimal
    type: TransactionType
    direction: AdjustmentDirection | None
    account_id: int
    account_name: str
    to_account_id: int | None
    to_account_name: str | None
    category_id: int | None
    category_name: str | None
    note: str | None
    created_at: datetime.datetime


class DeleteResponse(BaseModel):
    """Confirmation payload after deleting a record."""

    deleted: bool
    id: int


class CategoryExpenseTotal(BaseModel):
    """Total expense aggregated for one category."""

    category_id: int | None
    category_name: str
    total: Decimal


class PeriodReportRead(BaseModel):
    """Income, expense, net, and category expense breakdown for a date range."""

    start_date: datetime.date | None
    end_date: datetime.date | None
    total_income: Decimal
    total_expense: Decimal
    net: Decimal
    expense_by_category: list[CategoryExpenseTotal]


class StockCreate(BaseModel):
    """Request body to register a new stock in the portfolio."""

    symbol: str = Field(min_length=1, max_length=32)
    yahoo_symbol: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=150)
    risk_tier: RiskTier
    target_pct: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))
    current_price: Decimal | None = None
    is_active: bool = True

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Stock symbol cannot be blank.")
        return cleaned

    @field_validator("yahoo_symbol")
    @classmethod
    def normalize_yahoo_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Stock name cannot be blank.")
        return cleaned

    @field_validator("target_pct")
    @classmethod
    def validate_target_pct(cls, value: Decimal) -> Decimal:
        quantized = _validate_decimal_scale(value, field_label="target_pct", allow_zero=True)
        if quantized > Decimal("100.00"):
            raise ValueError("target_pct must be between 0 and 100.")
        return quantized

    @field_validator("current_price")
    @classmethod
    def validate_current_price(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal_scale(value, field_label="current_price", allow_zero=False)


class StockUpdate(BaseModel):
    """Request body to edit an existing stock."""

    symbol: str = Field(min_length=1, max_length=32)
    yahoo_symbol: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=150)
    risk_tier: RiskTier
    target_pct: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))
    is_active: bool = True

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Stock symbol cannot be blank.")
        return cleaned

    @field_validator("yahoo_symbol")
    @classmethod
    def normalize_yahoo_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Stock name cannot be blank.")
        return cleaned

    @field_validator("target_pct")
    @classmethod
    def validate_target_pct(cls, value: Decimal) -> Decimal:
        quantized = _validate_decimal_scale(value, field_label="target_pct", allow_zero=True)
        if quantized > Decimal("100.00"):
            raise ValueError("target_pct must be between 0 and 100.")
        return quantized


class StockPriceUpdate(BaseModel):
    """Request body to manually update a stock's current market price."""

    current_price: Decimal = Field(gt=Decimal("0"))

    @field_validator("current_price")
    @classmethod
    def validate_price(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="current_price", allow_zero=False)


class StockRead(BaseModel):
    """Stock metadata response payload with optional target-sum warning."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    symbol: str
    yahoo_symbol: str | None
    name: str
    risk_tier: RiskTier
    target_pct: Decimal
    current_price: Decimal | None
    highest_price_since_buy: Decimal | None
    price_updated_at: datetime.datetime | None
    price_updated_at_ist: str | None = None
    is_active: bool
    warning: str | None = None


class StockTradeCreate(BaseModel):
    """Request body to record a manual stock buy or sell."""

    stock_id: int
    side: TradeSide
    trade_date: datetime.date = Field(default_factory=datetime.date.today)
    quantity: int = Field(gt=0)
    price: Decimal = Field(gt=Decimal("0"))
    charges: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    note: str | None = None

    @field_validator("price")
    @classmethod
    def validate_price(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="price", allow_zero=False)

    @field_validator("charges")
    @classmethod
    def validate_charges(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="charges", allow_zero=True)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class StockTradeRead(BaseModel):
    """Stock trade response payload."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    stock_id: int
    stock_symbol: str
    stock_name: str
    side: TradeSide
    trade_date: datetime.date
    quantity: int
    price: Decimal
    charges: Decimal
    total_amount: Decimal
    note: str | None
    created_at: datetime.datetime


class StopLossRuleUpdate(BaseModel):
    """Request body to create or update a stock's stop-loss/profit-target rule."""

    stop_loss_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("99"))
    trailing_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("99"))
    profit_target_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1000"))
    is_active: bool = True
    cooldown_hours: int = Field(default=24, ge=0, le=720)

    @field_validator("stop_loss_pct")
    @classmethod
    def validate_stop_loss(cls, value: Decimal) -> Decimal:
        q = _validate_decimal_scale(value, field_label="stop_loss_pct", allow_zero=False)
        if q > Decimal("99.00"):
            raise ValueError("stop_loss_pct cannot exceed 99.00.")
        return q

    @field_validator("trailing_pct")
    @classmethod
    def validate_trailing(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        q = _validate_decimal_scale(value, field_label="trailing_pct", allow_zero=False)
        if q > Decimal("99.00"):
            raise ValueError("trailing_pct cannot exceed 99.00.")
        return q

    @field_validator("profit_target_pct")
    @classmethod
    def validate_profit_target(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        q = _validate_decimal_scale(value, field_label="profit_target_pct", allow_zero=False)
        if q > Decimal("1000.00"):
            raise ValueError("profit_target_pct cannot exceed 1000.00.")
        return q


class StopLossRuleRead(BaseModel):
    """Stop-loss rule response payload."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    stock_id: int
    stock_symbol: str
    stock_name: str
    risk_tier: RiskTier
    stop_loss_pct: Decimal
    trailing_pct: Decimal | None
    profit_target_pct: Decimal | None
    is_active: bool
    cooldown_hours: int
    last_alerted_at: datetime.datetime | None
    last_alerted_at_ist: str | None = None


class PriceHistoryRead(BaseModel):
    """Historical price point."""

    id: int
    stock_id: int
    symbol: str
    price: Decimal
    fetched_at: datetime.datetime
    fetched_at_ist: str


class AlertLogRead(BaseModel):
    """Alert log record."""

    id: int
    stock_id: int
    stock_symbol: str
    stock_name: str
    rule_type: RuleType
    trigger_price: Decimal | None
    reference_price: Decimal | None
    change_pct: Decimal | None
    message: str
    sent_ok: bool
    created_at: datetime.datetime
    created_at_ist: str


class TestAlertResponse(BaseModel):
    """Response payload for POST /alerts/test."""

    sent_ok: bool
    detail: str
    message: str


class PriceRefreshResponse(BaseModel):
    """Summary of manual or scheduled price refresh + rule evaluation."""

    updated_symbols: list[str]
    skipped_symbols: dict[str, str]
    errors: dict[str, str]
    alerts_created: int
    alerts_sent_ok: int


class StaleStockInfo(BaseModel):
    """Information about a stock whose price is currently stale or missing."""

    stock_id: int
    symbol: str
    name: str
    yahoo_symbol: str | None
    price_updated_at: datetime.datetime | None
    price_updated_at_ist: str | None


class MonitoringStatusRead(BaseModel):
    """Background monitoring scheduler status."""

    status: Literal["running", "paused"]
    is_paused: bool
    interval_minutes: int
    market_hours_now: bool
    last_run_at: datetime.datetime | None
    last_run_at_ist: str | None
    last_success: bool | None
    last_message: str | None
    next_run_at: datetime.datetime | None
    next_run_at_ist: str | None
    stale_stocks: list[StaleStockInfo]


class PortfolioItemRead(BaseModel):
    """Computed holding, P/L, allocation, drift, affordability, and rule status per stock."""

    stock_id: int
    symbol: str
    yahoo_symbol: str | None
    name: str
    risk_tier: RiskTier
    is_active: bool
    quantity_held: int
    average_buy_price: Decimal
    current_price: Decimal | None
    highest_price_since_buy: Decimal | None
    price_updated_at: datetime.datetime | None
    price_updated_at_ist: str | None
    price_freshness: PriceFreshness
    is_price_stale: bool
    invested_amount: Decimal
    current_value: Decimal | None
    unrealized_pl: Decimal | None
    unrealized_pl_pct: Decimal | None
    realized_pl: Decimal
    target_pct: Decimal
    actual_pct: Decimal
    drift_pct: Decimal
    drift_flag: bool
    target_amount: Decimal
    shares_possible: int | None
    affordability_cost: Decimal | None
    leftover_cash: Decimal | None
    not_affordable: bool
    affordability_status: str
    stop_loss_price: Decimal | None
    distance_to_stop_pct: Decimal | None
    rule_status: RuleStatus


class PortfolioRead(BaseModel):
    """Full portfolio view with per-stock holdings, allocation warnings, and totals."""

    portfolio_budget: Decimal
    drift_threshold: Decimal
    total_target_pct: Decimal
    target_pct_warning: str | None
    broker_cash: Decimal
    total_invested: Decimal
    total_current_value: Decimal
    total_unrealized_pl: Decimal
    total_unrealized_pl_pct: Decimal
    total_realized_pl: Decimal
    items: list[PortfolioItemRead]


class SettingsRead(BaseModel):
    """Portfolio and monitoring configuration settings."""

    portfolio_budget: Decimal
    drift_threshold: Decimal
    monitor_interval_minutes: int
    monitoring_paused: bool
    goal_reminders_enabled: bool
    recurring_reminders_enabled: bool
    min_trade_value: Decimal
    estimated_charges_pct: Decimal
    budget_alerts_enabled: bool


class SettingsUpdate(BaseModel):
    """Request body to update portfolio or monitoring settings."""

    portfolio_budget: Decimal | None = Field(default=None, gt=Decimal("0"))
    drift_threshold: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    monitor_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    monitoring_paused: bool | None = None
    goal_reminders_enabled: bool | None = None
    recurring_reminders_enabled: bool | None = None
    min_trade_value: Decimal | None = Field(default=None, ge=Decimal("0"))
    estimated_charges_pct: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("10")
    )
    budget_alerts_enabled: bool | None = None

    @field_validator("min_trade_value")
    @classmethod
    def validate_min_trade_value(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal_scale(value, field_label="min_trade_value", allow_zero=True)

    @field_validator("estimated_charges_pct")
    @classmethod
    def validate_estimated_charges(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        quantized = _validate_decimal_scale(
            value, field_label="estimated_charges_pct", allow_zero=True
        )
        if quantized > Decimal("10.00"):
            raise ValueError("estimated_charges_pct cannot exceed 10.00.")
        return quantized

    @field_validator("portfolio_budget")
    @classmethod
    def validate_budget(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal_scale(value, field_label="portfolio_budget", allow_zero=False)

    @field_validator("drift_threshold")
    @classmethod
    def validate_threshold(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        quantized = _validate_decimal_scale(
            value, field_label="drift_threshold", allow_zero=True
        )
        if quantized > Decimal("100.00"):
            raise ValueError("drift_threshold must be between 0 and 100.")
        return quantized


class GoalCreate(BaseModel):
    """Request body to create a new financial goal."""

    name: str = Field(min_length=1, max_length=120)
    account_id: int
    target_amount: Decimal = Field(gt=Decimal("0"))
    start_date: datetime.date = Field(default_factory=datetime.date.today)
    deadline: datetime.date
    priority: int = Field(default=1, ge=1, le=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Goal name cannot be blank.")
        return cleaned

    @field_validator("target_amount")
    @classmethod
    def validate_target_amount(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="target_amount", allow_zero=False)


class GoalUpdate(BaseModel):
    """Request body to update an existing goal."""

    name: str = Field(min_length=1, max_length=120)
    account_id: int
    target_amount: Decimal = Field(gt=Decimal("0"))
    start_date: datetime.date
    deadline: datetime.date
    priority: int = Field(default=1, ge=1, le=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Goal name cannot be blank.")
        return cleaned

    @field_validator("target_amount")
    @classmethod
    def validate_target_amount(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="target_amount", allow_zero=False)


class MissedGoalSuggestions(BaseModel):
    """Actionable recovery options for a missed goal."""

    suggested_new_deadline: datetime.date
    suggested_monthly_amount: Decimal
    note: str


class GoalRead(BaseModel):
    """Goal details with calculated balances, pace, projection, and status."""

    id: int
    name: str
    account_id: int
    account_name: str
    target_amount: Decimal
    current_amount: Decimal
    remaining_amount: Decimal
    start_date: datetime.date
    deadline: datetime.date
    days_left: int
    priority: int
    status: GoalStoredStatus
    tracking_status: GoalTrackingStatus
    progress_pct: Decimal
    required_per_day: Decimal
    required_per_week: Decimal
    required_per_month: Decimal
    actual_pace_per_day: Decimal
    projected_completion_date: datetime.date | None
    projected_reason: str | None
    missed_suggestions: MissedGoalSuggestions | None
    completed_at: datetime.datetime | None
    completed_at_ist: str | None
    created_at: datetime.datetime


class DailyGoalJobResponse(BaseModel):
    """Execution summary for the daily goal & recurring transfer job."""

    ran_at: datetime.datetime
    ran_at_ist: str
    reminders_enabled: bool
    goals_checked: int
    completed_count: int
    missed_count: int
    reminders_sent: int
    reminders_failed: int
    recurring_reminders_enabled: bool = True
    recurring_generated: int = 0
    recurring_reminders_sent: int = 0
    recurring_reminders_failed: int = 0
    details: list[str]


class RecurringTransferCreate(BaseModel):
    """Request body to create a recurring transfer reminder schedule."""

    name: str = Field(min_length=1, max_length=120)
    from_account_id: int
    to_account_id: int
    amount: Decimal = Field(gt=Decimal("0"))
    frequency: RecurringFrequency
    day_of_month: int | None = Field(default=None, ge=1, le=28)
    weekday: int | None = Field(default=None, ge=0, le=6)
    start_date: datetime.date = Field(default_factory=datetime.date.today)
    end_date: datetime.date | None = None
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Recurring transfer name cannot be blank.")
        return cleaned

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="amount", allow_zero=False)


class RecurringTransferUpdate(BaseModel):
    """Request body to update a recurring transfer reminder schedule."""

    name: str = Field(min_length=1, max_length=120)
    from_account_id: int
    to_account_id: int
    amount: Decimal = Field(gt=Decimal("0"))
    frequency: RecurringFrequency
    day_of_month: int | None = Field(default=None, ge=1, le=28)
    weekday: int | None = Field(default=None, ge=0, le=6)
    start_date: datetime.date
    end_date: datetime.date | None = None
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Recurring transfer name cannot be blank.")
        return cleaned

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="amount", allow_zero=False)


class RecurringTransferRead(BaseModel):
    """Recurring transfer schedule response."""

    id: int
    name: str
    from_account_id: int
    from_account_name: str
    to_account_id: int
    to_account_name: str
    amount: Decimal
    frequency: RecurringFrequency
    day_of_month: int | None
    weekday: int | None
    start_date: datetime.date
    end_date: datetime.date | None
    is_active: bool
    next_due_date: datetime.date | None
    created_at: datetime.datetime


class RecurringDoneRequest(BaseModel):
    """Optional overrides when confirming a recurring transfer occurrence."""

    amount: Decimal | None = Field(default=None, gt=Decimal("0"))
    date: datetime.date | None = None

    @field_validator("amount")
    @classmethod
    def validate_override_amount(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal_scale(value, field_label="amount", allow_zero=False)


class RecurringOccurrenceRead(BaseModel):
    """One scheduled recurring transfer occurrence with status and linked transaction info."""

    id: int
    recurring_id: int
    name: str
    from_account_id: int
    from_account_name: str
    to_account_id: int
    to_account_name: str
    scheduled_amount: Decimal
    actual_amount: Decimal | None
    frequency: RecurringFrequency
    due_date: datetime.date
    days_until_due: int
    is_overdue: bool
    status: RecurringOccurrenceStatus
    transaction_id: int | None
    transaction_date: datetime.date | None
    resolved_at: datetime.datetime | None
    resolved_at_ist: str | None
    reminded_at: datetime.datetime | None
    reminded_at_ist: str | None


class DashboardUpcomingItem(BaseModel):
    """Chronological upcoming item combining recurring transfers and goal deadlines."""

    kind: UpcomingItemKind
    date: datetime.date
    days_until: int
    title: str
    subtitle: str
    amount: Decimal
    status: str
    occurrence_id: int | None = None
    goal_id: int | None = None


class DashboardUpcomingRead(BaseModel):
    """Next 30 days of due recurring transfers and upcoming goal deadlines in date order."""

    window_start: datetime.date
    window_end: datetime.date
    due_transfers_count: int
    goal_deadlines_count: int
    items: list[DashboardUpcomingItem]


class RebalanceItemRead(BaseModel):
    """Rebalancing suggestion row for one active stock (suggestion only)."""

    stock_id: int
    symbol: str
    name: str
    risk_tier: RiskTier
    quantity_held: int
    avg_buy_price: Decimal
    current_price: Decimal | None
    price_freshness: PriceFreshness
    current_value: Decimal
    target_value: Decimal
    current_pct: Decimal
    target_pct: Decimal
    drift_pct: Decimal
    action: RebalanceAction
    shares: int
    estimated_amount: Decimal
    estimated_charges: Decimal
    reason: str
    estimated_realized_pl: Decimal | None = None
    tax_note: str | None = None


class RebalanceResponse(BaseModel):
    """Portfolio rebalancing summary and per-stock BUY/SELL/HOLD suggestions."""

    portfolio_budget: Decimal
    drift_threshold: Decimal
    min_trade_value: Decimal
    estimated_charges_pct: Decimal
    total_target_pct: Decimal
    target_pct_warning: str | None
    broker_cash: Decimal
    holdings_value: Decimal
    total_portfolio_value: Decimal
    estimated_sell_proceeds_net: Decimal
    estimated_buy_cost: Decimal
    estimated_leftover_cash: Decimal
    disclaimer: str
    items: list[RebalanceItemRead]


class BudgetCreate(BaseModel):
    """Request body to create a monthly spending budget for an expense category."""

    category_id: int
    monthly_limit: Decimal = Field(gt=Decimal("0"))
    is_active: bool = True

    @field_validator("monthly_limit")
    @classmethod
    def validate_monthly_limit(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="monthly_limit", allow_zero=False)


class BudgetUpdate(BaseModel):
    """Request body to update an existing category budget."""

    monthly_limit: Decimal = Field(gt=Decimal("0"))
    is_active: bool = True

    @field_validator("monthly_limit")
    @classmethod
    def validate_monthly_limit(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="monthly_limit", allow_zero=False)


class BudgetRead(BaseModel):
    """Configured category budget."""

    id: int
    category_id: int
    category_name: str
    monthly_limit: Decimal
    is_active: bool


class BudgetStatusItem(BaseModel):
    """Monthly spending status for one budgeted expense category."""

    budget_id: int
    category_id: int
    category_name: str
    month: str
    monthly_limit: Decimal
    spent: Decimal
    remaining: Decimal
    pct_used: Decimal
    status: BudgetStatusLabel


class BalanceAlertCreate(BaseModel):
    """Request body to configure a low-balance alert for an account bucket."""

    account_id: int
    min_balance: Decimal = Field(ge=Decimal("0"))
    is_active: bool = True

    @field_validator("min_balance")
    @classmethod
    def validate_min_balance(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="min_balance", allow_zero=True)


class BalanceAlertUpdate(BaseModel):
    """Request body to update a bucket low-balance alert threshold."""

    min_balance: Decimal = Field(ge=Decimal("0"))
    is_active: bool = True

    @field_validator("min_balance")
    @classmethod
    def validate_min_balance(cls, value: Decimal) -> Decimal:
        return _validate_decimal_scale(value, field_label="min_balance", allow_zero=True)


class BalanceAlertRead(BaseModel):
    """Low-balance alert configuration and live status for a bucket."""

    id: int
    account_id: int
    account_name: str
    min_balance: Decimal
    current_balance: Decimal
    is_below_min: bool
    is_active: bool
    last_alerted_at: datetime.datetime | None
    last_alerted_at_ist: str | None


class EmergencyFundSettingsRead(BaseModel):
    """Emergency fund target, counted accounts, lookback, and manual override settings."""

    target_months: int
    lookback_months: int
    account_ids: list[int]
    account_names: list[str]
    manual_monthly_expense: Decimal | None


class EmergencyFundSettingsUpdate(BaseModel):
    """Request body to update emergency fund settings."""

    target_months: int | None = Field(default=None, ge=1, le=60)
    lookback_months: int | None = Field(default=None, ge=1, le=24)
    account_ids: list[int] | None = None
    manual_monthly_expense: Decimal | None = None
    clear_manual_override: bool = False

    @field_validator("manual_monthly_expense")
    @classmethod
    def validate_manual_expense(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal_scale(value, field_label="manual_monthly_expense", allow_zero=False)


class EmergencyFundRead(BaseModel):
    """Computed emergency fund target, coverage months, shortfall, and status."""

    has_enough_data: bool
    message: str | None
    expense_source: Literal["calculated", "manual_override", "none"]
    target_months: int
    lookback_months: int
    manual_monthly_expense: Decimal | None
    account_ids: list[int]
    account_names: list[str]
    avg_monthly_expense: Decimal | None
    target_amount: Decimal | None
    current_amount: Decimal
    shortfall: Decimal | None
    months_covered: Decimal | None
    progress_pct: Decimal | None
    status: str


class EmergencyGoalCreateRequest(BaseModel):
    """Optional overrides when linking an emergency fund goal on Bank C."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    deadline: datetime.date | None = None
    priority: int = Field(default=1, ge=1, le=100)


class NetWorthSnapshotRead(BaseModel):
    """Daily net worth breakdown snapshot response."""

    id: int
    snapshot_date: datetime.date
    bank_total: Decimal
    cash_total: Decimal
    broker_cash: Decimal
    holdings_value: Decimal
    total: Decimal
    created_at: datetime.datetime
    created_at_ist: str


class CategoryIncomeTotal(BaseModel):
    """Total income grouped by category for a reporting period."""

    category_id: int | None
    category_name: str
    total: Decimal


class TopExpenseItem(BaseModel):
    """Single top expense item within a monthly report."""

    transaction_id: int
    date: datetime.date
    amount: Decimal
    category_name: str
    account_name: str
    note: str | None


class MonthComparisonMetric(BaseModel):
    """Month-over-month metric comparison (Rs and %)."""

    current: Decimal
    previous: Decimal
    change_rs: Decimal
    change_pct: Decimal | None


class MonthlyReportComparison(BaseModel):
    """Month-over-month delta against the prior calendar month."""

    previous_month: str
    income: MonthComparisonMetric
    expense: MonthComparisonMetric
    net_saving: MonthComparisonMetric


class PortfolioMonthlySummary(BaseModel):
    """Portfolio metrics and trade P/L activity within a reporting month."""

    current_invested: Decimal
    current_holdings_value: Decimal
    unrealized_pl: Decimal
    unrealized_pl_pct: Decimal
    realized_pl_in_month: Decimal
    realized_pl_total: Decimal
    buys_in_month: Decimal
    sells_in_month: Decimal


class NetWorthMonthSpan(BaseModel):
    """Net worth snapshot progression within a reporting month (if snapshots exist)."""

    start_date: datetime.date
    start_total: Decimal
    end_date: datetime.date
    end_total: Decimal
    change_rs: Decimal
    change_pct: Decimal | None


class MonthlyReportRead(BaseModel):
    """Comprehensive monthly financial report combining ledger, budgets, goals, portfolio, and snapshots."""

    month: str
    start_date: datetime.date
    end_date: datetime.date
    total_income: Decimal
    total_expense: Decimal
    net_saving: Decimal
    savings_rate_pct: Decimal
    savings_rate_note: str | None
    expense_by_category: list[CategoryExpenseTotal]
    income_by_category: list[CategoryIncomeTotal]
    top_expenses: list[TopExpenseItem]
    comparison: MonthlyReportComparison
    budgets: list[BudgetStatusItem]
    goals: list[GoalRead]
    portfolio: PortfolioMonthlySummary
    net_worth: NetWorthMonthSpan | None
