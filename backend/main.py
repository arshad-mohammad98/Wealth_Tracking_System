"""FastAPI application entrypoint and API routes for Wealth_Tracking_System."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
import datetime

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend import portfolio_services, services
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
    PortfolioRead,
    SettingsRead,
    SettingsUpdate,
    StockCreate,
    StockPriceUpdate,
    StockRead,
    StockTradeCreate,
    StockTradeRead,
    StockUpdate,
    SummaryRead,
    TradeSide,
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


def create_app(database_url: str | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    state: dict[str, Engine | sessionmaker[Session] | None] = {
        "engine": None,
        "session_factory": None,
    }

    def _ensure_db() -> tuple[Engine, sessionmaker[Session]]:
        if state["engine"] is None or state["session_factory"] is None:
            resolved_url = database_url or get_database_url()
            engine = create_db_engine(resolved_url)
            state["engine"] = engine
            state["session_factory"] = create_session_factory(engine)
        return state["engine"], state["session_factory"]  # type: ignore[return-value]

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        engine, session_factory = _ensure_db()
        init_db(engine, session_factory)
        try:
            yield
        finally:
            engine.dispose()
            state["engine"] = None
            state["session_factory"] = None

    def get_db() -> Generator[Session, None, None]:
        _, session_factory = _ensure_db()
        yield from get_db_from_factory(session_factory)

    application = FastAPI(title="Wealth_Tracking_System", lifespan=lifespan)

    @application.get("/health")
    def health(db: Session = Depends(get_db)) -> dict[str, str]:
        """Verify database connectivity and return service health status."""
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Database connection failed: {exc}",
            ) from exc
        return {"status": "ok", "database": "connected"}

    @application.get("/accounts", response_model=list[AccountRead])
    def read_accounts(db: Session = Depends(get_db)) -> list[AccountRead]:
        """Return all active accounts with current computed balances."""
        return services.get_accounts_with_balances(db)

    @application.get("/summary", response_model=SummaryRead)
    def read_summary(db: Session = Depends(get_db)) -> SummaryRead:
        """Return bucket balances, broker cash, holdings valuation, and net worth."""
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
        """Delete a transaction if removing it leaves all account balances non-negative."""
        try:
            services.delete_transaction(db, transaction_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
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

    # ---- Phase 2: Portfolio & Stock Endpoints ----

    @application.get("/stocks", response_model=list[StockRead])
    def read_stocks(
        active_only: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> list[StockRead]:
        """Return tracked stocks."""
        return portfolio_services.list_stocks(db, active_only=active_only)

    @application.post(
        "/stocks",
        response_model=StockRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_stock(
        payload: StockCreate,
        db: Session = Depends(get_db),
    ) -> StockRead:
        """Create a new tracked stock."""
        try:
            return portfolio_services.create_stock(db, payload)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/stocks/{stock_id}", response_model=StockRead)
    def edit_stock(
        stock_id: int,
        payload: StockUpdate,
        db: Session = Depends(get_db),
    ) -> StockRead:
        """Update stock metadata and target allocation."""
        try:
            return portfolio_services.update_stock(db, stock_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/stocks/{stock_id}/price", response_model=StockRead)
    def edit_stock_price(
        stock_id: int,
        payload: StockPriceUpdate,
        db: Session = Depends(get_db),
    ) -> StockRead:
        """Manually update a stock's current price."""
        try:
            return portfolio_services.update_stock_price(db, stock_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.post(
        "/stock-trades",
        response_model=StockTradeRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_stock_trade(
        payload: StockTradeCreate,
        db: Session = Depends(get_db),
    ) -> StockTradeRead:
        """Record a manual stock buy or sell trade."""
        try:
            return portfolio_services.create_stock_trade(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.get("/stock-trades", response_model=list[StockTradeRead])
    def read_stock_trades(
        stock_id: int | None = Query(default=None),
        side: TradeSide | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[StockTradeRead]:
        """List stock trades matching optional filters, newest first."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return portfolio_services.list_stock_trades(
                db,
                stock_id=stock_id,
                side=side,
                start_date=parsed_start,
                end_date=parsed_end,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/stock-trades/{trade_id}", response_model=DeleteResponse)
    def remove_stock_trade(
        trade_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a stock trade if held quantity and broker cash remain non-negative."""
        try:
            portfolio_services.delete_stock_trade(db, trade_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=trade_id)

    @application.get("/portfolio", response_model=PortfolioRead)
    def read_portfolio(db: Session = Depends(get_db)) -> PortfolioRead:
        """Return portfolio holdings, P/L, allocation drift, affordability, and totals."""
        return portfolio_services.get_portfolio(db)

    @application.get("/settings", response_model=SettingsRead)
    def read_settings(db: Session = Depends(get_db)) -> SettingsRead:
        """Return portfolio budget and drift threshold settings."""
        return portfolio_services.get_settings(db)

    @application.put("/settings", response_model=SettingsRead)
    def edit_settings(
        payload: SettingsUpdate,
        db: Session = Depends(get_db),
    ) -> SettingsRead:
        """Update portfolio budget and/or drift threshold settings."""
        return portfolio_services.update_settings(db, payload)

    return application


app = create_app()
