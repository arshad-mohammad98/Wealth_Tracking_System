"""FastAPI application entrypoint and API routes for Wealth_Tracking_System."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
import datetime

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend import services
from backend.database import (
    create_db_engine,
    create_session_factory,
    get_database_url,
    get_db_from_factory,
    init_db,
)
from backend.schemas import (
    AccountRead,
    CategoryKind,
    CategoryRead,
    DeleteResponse,
    PeriodReportRead,
    SummaryRead,
    TransactionCreate,
    TransactionRead,
    TransactionType,
)


def _parse_optional_date(raw_value: str | None, field_name: str) -> datetime.date | None:
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    try:
        return datetime.date.fromisoformat(cleaned)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name} format '{raw_value}'. Expected YYYY-MM-DD.",
        ) from exc


def health() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}


def create_app(database_url: str | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_url = database_url or get_database_url()
    engine = create_db_engine(resolved_url)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        init_db(engine, session_factory)
        try:
            yield
        finally:
            engine.dispose()

    def get_db() -> Generator[Session, None, None]:
        yield from get_db_from_factory(session_factory)

    application = FastAPI(title="Wealth_Tracking_System", lifespan=lifespan)

    application.add_api_route("/health", health, methods=["GET"])

    @application.get("/accounts", response_model=list[AccountRead])
    def read_accounts(db: Session = Depends(get_db)) -> list[AccountRead]:
        """Return all active accounts with current computed balances."""
        return services.get_accounts_with_balances(db)

    @application.get("/summary", response_model=SummaryRead)
    def read_summary(db: Session = Depends(get_db)) -> SummaryRead:
        """Return all account balances and total net worth."""
        return services.get_summary(db)

    @application.get("/categories", response_model=list[CategoryRead])
    def read_categories(
        kind: CategoryKind | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[CategoryRead]:
        """Return all categories, optionally filtered by kind (income/expense)."""
        categories = services.list_categories(db, kind=kind)
        return [CategoryRead.model_validate(cat) for cat in categories]

    @application.post(
        "/transactions",
        response_model=TransactionRead,
        status_code=status.HTTP_201_CREATED,
    )
    def create_transaction(
        payload: TransactionCreate,
        db: Session = Depends(get_db),
    ) -> TransactionRead:
        """Validate and create a new transaction."""
        try:
            return services.create_transaction(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.get("/transactions", response_model=list[TransactionRead])
    def read_transactions(
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        account_id: int | None = Query(default=None),
        type: TransactionType | None = Query(default=None),
        category_id: int | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[TransactionRead]:
        """List transactions matching optional filters, newest first."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return services.list_transactions(
                db,
                start_date=parsed_start,
                end_date=parsed_end,
                account_id=account_id,
                tx_type=type,
                category_id=category_id,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/transactions/{transaction_id}", response_model=DeleteResponse)
    def remove_transaction(
        transaction_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a transaction by ID."""
        try:
            services.delete_transaction(db, transaction_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=transaction_id)

    @application.get("/report/period", response_model=PeriodReportRead)
    def read_period_report(
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> PeriodReportRead:
        """Return income, expense, net, and category expense breakdown for a date range."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return services.get_period_report(db, start_date=parsed_start, end_date=parsed_end)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return application


app = create_app()
