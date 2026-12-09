"""Pydantic schemas for request validation and API responses."""

import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AccountType = Literal["bank", "broker", "cash"]
CategoryKind = Literal["income", "expense"]
TransactionType = Literal["income", "expense", "transfer", "adjustment"]
AdjustmentDirection = Literal["plus", "minus"]

TWO_PLACES = Decimal("0.01")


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
    """Portfolio bucket balances and overall net worth."""

    accounts: list[AccountRead]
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
        if not value.is_finite():
            raise ValueError("Amount must be a finite number.")
        if value <= Decimal("0"):
            raise ValueError("Amount must be greater than 0.")
        quantized = value.quantize(TWO_PLACES)
        if quantized != value:
            raise ValueError("Amount must have at most 2 decimal places.")
        return quantized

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
    """Confirmation payload after deleting a transaction."""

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
