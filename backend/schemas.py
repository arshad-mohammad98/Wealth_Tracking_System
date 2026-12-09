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
    name: str
    risk_tier: RiskTier
    target_pct: Decimal
    current_price: Decimal | None
    price_updated_at: datetime.datetime | None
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


class PortfolioItemRead(BaseModel):
    """Computed holding, P/L, allocation, drift, and affordability row per stock."""

    stock_id: int
    symbol: str
    name: str
    risk_tier: RiskTier
    is_active: bool
    quantity_held: int
    average_buy_price: Decimal
    current_price: Decimal | None
    price_updated_at: datetime.datetime | None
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
    """Portfolio configuration settings."""

    portfolio_budget: Decimal
    drift_threshold: Decimal


class SettingsUpdate(BaseModel):
    """Request body to update portfolio budget and/or drift threshold."""

    portfolio_budget: Decimal | None = Field(default=None, gt=Decimal("0"))
    drift_threshold: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))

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
