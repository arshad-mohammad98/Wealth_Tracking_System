"""FastAPI application entrypoint, APScheduler lifecycle, and API routes."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
import datetime
import io
import logging
import os

from dotenv import load_dotenv
from fastapi import Body, Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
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
from backend.scheduler import (
    MonitoringScheduler,
    get_monitoring_status,
    run_daily_goal_job,
    run_monitoring_cycle,
)
from backend.schemas import (
    AccountRead,
    AlertLogRead,
    BalanceAlertCreate,
    BalanceAlertRead,
    BalanceAlertUpdate,
    BudgetCreate,
    BudgetRead,
    BudgetStatusItem,
    BudgetUpdate,
    CategoryKind,
    CategoryRead,
    DailyGoalJobResponse,
    DashboardUpcomingRead,
    DeleteResponse,
    EmergencyFundRead,
    EmergencyFundSettingsRead,
    EmergencyFundSettingsUpdate,
    EmergencyGoalCreateRequest,
    GoalCreate,
    GoalRead,
    GoalUpdate,
    MonitoringStatusRead,
    MonthlyReportRead,
    NetWorthSnapshotRead,
    PeriodReportRead,
    PortfolioRead,
    PriceHistoryRead,
    PriceRefreshResponse,
    RebalanceResponse,
    RecurringDoneRequest,
    RecurringOccurrenceRead,
    RecurringOccurrenceStatus,
    RecurringTransferCreate,
    RecurringTransferRead,
    RecurringTransferUpdate,
    RuleType,
    SettingsRead,
    SettingsUpdate,
    StockCreate,
    StockPriceUpdate,
    StockRead,
    StockTradeCreate,
    StockTradeRead,
    StockUpdate,
    StopLossRuleRead,
    StopLossRuleUpdate,
    SummaryRead,
    TestAlertResponse,
    TradeSide,
    TransactionCreate,
    TransactionRead,
    TransactionType,
)
from backend.services import budgets as budget_services
from backend.services import emergency as emergency_services
from backend.services import goals as goal_services
from backend.services import rebalance as rebalance_services
from backend.services import recurring as recurring_services
from backend.services import reports as report_services
from backend.services.notify import send_test_alert

logger = logging.getLogger(__name__)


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


def _get_cors_origins() -> list[str]:
    load_dotenv()
    raw = os.getenv("CORS_ORIGINS", "")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(
    database_url: str | None = None,
    *,
    enable_scheduler: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    state: dict[str, Engine | sessionmaker[Session] | MonitoringScheduler | None] = {
        "engine": None,
        "session_factory": None,
        "scheduler": None,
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

        scheduler: MonitoringScheduler | None = None
        if enable_scheduler:
            with session_factory() as db:
                current_settings = portfolio_services.get_settings(db)
            scheduler = MonitoringScheduler(session_factory)
            scheduler.start(current_settings.monitor_interval_minutes)
            state["scheduler"] = scheduler

        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.stop()
            state["scheduler"] = None
            engine.dispose()
            state["engine"] = None
            state["session_factory"] = None

    def get_db() -> Generator[Session, None, None]:
        _, session_factory = _ensure_db()
        yield from get_db_from_factory(session_factory)

    application = FastAPI(title="Wealth_Tracking_System", lifespan=lifespan)

    cors_origins = _get_cors_origins()
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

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
        """Validate and create a new transaction (and run budget/balance checks for expenses)."""
        try:
            created = services.create_transaction(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        if created.type == "expense":
            try:
                current_settings = portfolio_services.get_settings(db)
                budget_services.check_and_dispatch_budget_and_balance_alerts(
                    db,
                    budget_alerts_enabled=current_settings.budget_alerts_enabled,
                    target_month=created.date.strftime("%Y-%m"),
                    category_id=created.category_id,
                    account_id=created.account_id,
                )
            except Exception as exc:  # pragma: no cover - alert failures must not fail request
                logger.warning("Post-expense alert check failed: %s", exc)

        return created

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
        """Create a new tracked stock with default stop-loss rule."""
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
        """Return portfolio holdings, P/L, allocation drift, affordability, and rule status."""
        return portfolio_services.get_portfolio(db)

    @application.get("/settings", response_model=SettingsRead)
    def read_settings(db: Session = Depends(get_db)) -> SettingsRead:
        """Return portfolio and monitoring settings."""
        return portfolio_services.get_settings(db)

    @application.put("/settings", response_model=SettingsRead)
    def edit_settings(
        payload: SettingsUpdate,
        db: Session = Depends(get_db),
    ) -> SettingsRead:
        """Update portfolio and/or monitoring settings."""
        updated = portfolio_services.update_settings(db, payload)
        scheduler = state.get("scheduler")
        if (
            isinstance(scheduler, MonitoringScheduler)
            and payload.monitor_interval_minutes is not None
        ):
            scheduler.reschedule(updated.monitor_interval_minutes)
        return updated

    # ---- Phase 3: Rules, Live Prices, Alerts & Monitoring ----

    @application.get("/stocks/{stock_id}/rule", response_model=StopLossRuleRead)
    def read_stock_rule(
        stock_id: int,
        db: Session = Depends(get_db),
    ) -> StopLossRuleRead:
        """Get a stock's stop-loss rule (creating risk-tier default if none exists)."""
        try:
            return portfolio_services.get_stock_rule(db, stock_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.put("/stocks/{stock_id}/rule", response_model=StopLossRuleRead)
    def edit_stock_rule(
        stock_id: int,
        payload: StopLossRuleUpdate,
        db: Session = Depends(get_db),
    ) -> StopLossRuleRead:
        """Create or update a stock's stop-loss/trailing/profit-target rule."""
        try:
            return portfolio_services.upsert_stock_rule(db, stock_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.post("/rules/{rule_id}/reset", response_model=StopLossRuleRead)
    def reset_rule(
        rule_id: int,
        db: Session = Depends(get_db),
    ) -> StopLossRuleRead:
        """Clear last_alerted_at on a rule."""
        try:
            return portfolio_services.reset_rule_cooldown(db, rule_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.post("/prices/refresh", response_model=PriceRefreshResponse)
    def refresh_prices_now() -> PriceRefreshResponse:
        """Manually fetch live prices and evaluate stop-loss rules immediately."""
        _, session_factory = _ensure_db()
        result = run_monitoring_cycle(session_factory, force=True)
        assert result is not None
        return result

    @application.get("/prices/history", response_model=list[PriceHistoryRead])
    def read_price_history(
        stock_id: int | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[PriceHistoryRead]:
        """Return historical fetched prices ordered chronologically."""
        try:
            return portfolio_services.list_price_history(db, stock_id=stock_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.get("/alerts", response_model=list[AlertLogRead])
    def read_alerts(
        stock_id: int | None = Query(default=None),
        rule_type: RuleType | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[AlertLogRead]:
        """List alert log entries newest first with optional filters."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return portfolio_services.list_alerts(
                db,
                stock_id=stock_id,
                rule_type=rule_type,
                start_date=parsed_start,
                end_date=parsed_end,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post("/alerts/test", response_model=TestAlertResponse)
    def trigger_test_alert() -> TestAlertResponse:
        """Send a test Telegram message."""
        sent_ok, detail, msg = send_test_alert()
        return TestAlertResponse(sent_ok=sent_ok, detail=detail, message=msg)

    @application.get("/monitoring/status", response_model=MonitoringStatusRead)
    def read_monitoring_status(db: Session = Depends(get_db)) -> MonitoringStatusRead:
        """Return scheduler status, last/next run timestamps, and stale stocks."""
        scheduler = state.get("scheduler")
        return get_monitoring_status(
            db,
            scheduler=scheduler if isinstance(scheduler, MonitoringScheduler) else None,
        )

    # ---- Phase 4A Part 1: Goals & Daily Job Endpoints ----

    @application.get("/goals", response_model=list[GoalRead])
    def read_goals(db: Session = Depends(get_db)) -> list[GoalRead]:
        """Return all goals ordered by priority with live pace and status calculations."""
        return goal_services.list_goals(db)

    @application.post(
        "/goals",
        response_model=GoalRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_goal(
        payload: GoalCreate,
        db: Session = Depends(get_db),
    ) -> GoalRead:
        """Create a savings or bucket goal."""
        try:
            return goal_services.create_goal(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/goals/{goal_id}", response_model=GoalRead)
    def edit_goal(
        goal_id: int,
        payload: GoalUpdate,
        db: Session = Depends(get_db),
    ) -> GoalRead:
        """Update goal details."""
        try:
            return goal_services.update_goal(db, goal_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/goals/{goal_id}", response_model=DeleteResponse)
    def remove_goal(
        goal_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a goal and its sent reminder history."""
        try:
            goal_services.delete_goal(db, goal_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=goal_id)

    @application.post("/goals/{goal_id}/complete", response_model=GoalRead)
    def mark_goal_completed(
        goal_id: int,
        db: Session = Depends(get_db),
    ) -> GoalRead:
        """Mark a goal as completed."""
        try:
            return goal_services.complete_goal(db, goal_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post("/goals/{goal_id}/cancel", response_model=GoalRead)
    def mark_goal_cancelled(
        goal_id: int,
        db: Session = Depends(get_db),
    ) -> GoalRead:
        """Mark a goal as cancelled."""
        try:
            return goal_services.cancel_goal(db, goal_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post("/jobs/daily/run", response_model=DailyGoalJobResponse)
    def trigger_daily_goal_job() -> DailyGoalJobResponse:
        """Run the daily 09:00 IST goal and recurring transfer status & Telegram reminder check."""
        _, session_factory = _ensure_db()
        return run_daily_goal_job(session_factory)

    # ---- Phase 4A Part 2: Recurring Transfer & Dashboard Upcoming Endpoints ----

    @application.get("/recurring", response_model=list[RecurringTransferRead])
    def read_recurring_transfers(db: Session = Depends(get_db)) -> list[RecurringTransferRead]:
        """List recurring transfer schedules."""
        return recurring_services.list_recurring_transfers(db)

    @application.post(
        "/recurring",
        response_model=RecurringTransferRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_recurring_transfer(
        payload: RecurringTransferCreate,
        db: Session = Depends(get_db),
    ) -> RecurringTransferRead:
        """Create a recurring transfer reminder schedule."""
        try:
            return recurring_services.create_recurring_transfer(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/recurring/{recurring_id}", response_model=RecurringTransferRead)
    def edit_recurring_transfer(
        recurring_id: int,
        payload: RecurringTransferUpdate,
        db: Session = Depends(get_db),
    ) -> RecurringTransferRead:
        """Update a recurring schedule; regenerates only pending future occurrences."""
        try:
            return recurring_services.update_recurring_transfer(db, recurring_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/recurring/{recurring_id}", response_model=DeleteResponse)
    def remove_recurring_transfer(
        recurring_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a recurring schedule and its pending future occurrences; keeps done history."""
        try:
            recurring_services.delete_recurring_transfer(db, recurring_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=recurring_id)

    @application.get("/recurring/occurrences", response_model=list[RecurringOccurrenceRead])
    def read_recurring_occurrences(
        occ_status: RecurringOccurrenceStatus | None = Query(default=None, alias="status"),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[RecurringOccurrenceRead]:
        """List recurring transfer occurrences with optional status and date filters."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return recurring_services.list_occurrences(
                db,
                status=occ_status,
                start_date=parsed_start,
                end_date=parsed_end,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post(
        "/recurring/occurrences/{occurrence_id}/done",
        response_model=RecurringOccurrenceRead,
    )
    def confirm_recurring_occurrence(
        occurrence_id: int,
        payload: RecurringDoneRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> RecurringOccurrenceRead:
        """Confirm a pending recurring transfer by creating a normal transfer transaction."""
        try:
            return recurring_services.mark_occurrence_done(db, occurrence_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post(
        "/recurring/occurrences/{occurrence_id}/skip",
        response_model=RecurringOccurrenceRead,
    )
    def skip_recurring_occurrence(
        occurrence_id: int,
        db: Session = Depends(get_db),
    ) -> RecurringOccurrenceRead:
        """Skip a pending recurring transfer occurrence without creating a transaction."""
        try:
            return recurring_services.skip_occurrence(db, occurrence_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.get("/dashboard/upcoming", response_model=DashboardUpcomingRead)
    def read_dashboard_upcoming(db: Session = Depends(get_db)) -> DashboardUpcomingRead:
        """Return next 30 days of pending due occurrences and active goal deadlines sorted by date."""
        return recurring_services.get_dashboard_upcoming(db)

    # ---- Phase 4B Part 1: Rebalancing, Category Budgets & Low-Balance Alerts ----

    @application.get("/rebalance", response_model=RebalanceResponse)
    def read_rebalance(db: Session = Depends(get_db)) -> RebalanceResponse:
        """Return BUY/SELL/HOLD portfolio rebalancing suggestions (suggestions only)."""
        try:
            return rebalance_services.get_rebalance_suggestions(db)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.get("/budgets", response_model=list[BudgetRead])
    def read_budgets(db: Session = Depends(get_db)) -> list[BudgetRead]:
        """List configured monthly expense category budgets."""
        return budget_services.list_budgets(db)

    @application.get("/budgets/status", response_model=list[BudgetStatusItem])
    def read_budgets_status(
        month: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[BudgetStatusItem]:
        """Compute spent, remaining, % used, and OK/WARNING/OVER status for a month (YYYY-MM)."""
        try:
            return budget_services.get_budgets_status(db, month=month)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post(
        "/budgets",
        response_model=BudgetRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_budget(
        payload: BudgetCreate,
        db: Session = Depends(get_db),
    ) -> BudgetRead:
        """Create a monthly limit for an expense category."""
        try:
            return budget_services.create_budget(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/budgets/{budget_id}", response_model=BudgetRead)
    def edit_budget(
        budget_id: int,
        payload: BudgetUpdate,
        db: Session = Depends(get_db),
    ) -> BudgetRead:
        """Update a category budget's limit or active flag."""
        try:
            return budget_services.update_budget(db, budget_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/budgets/{budget_id}", response_model=DeleteResponse)
    def remove_budget(
        budget_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a category budget and its alert history."""
        try:
            budget_services.delete_budget(db, budget_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=budget_id)

    @application.get("/balance-alerts", response_model=list[BalanceAlertRead])
    def read_balance_alerts(db: Session = Depends(get_db)) -> list[BalanceAlertRead]:
        """List configured low-balance alerts with current bucket balances."""
        return budget_services.list_balance_alerts(db)

    @application.post(
        "/balance-alerts",
        response_model=BalanceAlertRead,
        status_code=status.HTTP_201_CREATED,
    )
    def add_balance_alert(
        payload: BalanceAlertCreate,
        db: Session = Depends(get_db),
    ) -> BalanceAlertRead:
        """Configure a low-balance alert threshold for an active bucket."""
        try:
            return budget_services.create_balance_alert(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.put("/balance-alerts/{alert_id}", response_model=BalanceAlertRead)
    def edit_balance_alert(
        alert_id: int,
        payload: BalanceAlertUpdate,
        db: Session = Depends(get_db),
    ) -> BalanceAlertRead:
        """Update a low-balance threshold or active toggle."""
        try:
            return budget_services.update_balance_alert(db, alert_id, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.delete("/balance-alerts/{alert_id}", response_model=DeleteResponse)
    def remove_balance_alert(
        alert_id: int,
        db: Session = Depends(get_db),
    ) -> DeleteResponse:
        """Delete a bucket low-balance alert."""
        try:
            budget_services.delete_balance_alert(db, alert_id)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return DeleteResponse(deleted=True, id=alert_id)

    # ---- Phase 4B Part 2: Emergency Fund, Net Worth Snapshots, Reports & Exports ----

    @application.get("/emergency-fund", response_model=EmergencyFundRead)
    def read_emergency_fund(db: Session = Depends(get_db)) -> EmergencyFundRead:
        """Compute emergency fund target, months covered, shortfall, and status."""
        return emergency_services.get_emergency_fund_status(db)

    @application.get("/emergency-fund/settings", response_model=EmergencyFundSettingsRead)
    def read_emergency_fund_settings(
        db: Session = Depends(get_db),
    ) -> EmergencyFundSettingsRead:
        """Return emergency fund configuration settings."""
        return emergency_services.get_emergency_fund_settings(db)

    @application.put("/emergency-fund/settings", response_model=EmergencyFundSettingsRead)
    def edit_emergency_fund_settings(
        payload: EmergencyFundSettingsUpdate,
        db: Session = Depends(get_db),
    ) -> EmergencyFundSettingsRead:
        """Update emergency fund configuration settings."""
        try:
            return emergency_services.update_emergency_fund_settings(db, payload)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post(
        "/emergency-fund/create-goal",
        response_model=GoalRead,
        status_code=status.HTTP_201_CREATED,
    )
    def create_goal_for_emergency_fund(
        payload: EmergencyGoalCreateRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> GoalRead:
        """Create a Goal on Bank C using the calculated emergency fund target amount."""
        try:
            return emergency_services.create_emergency_fund_goal(db, payload)
        except services.NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.post("/snapshots/run", response_model=NetWorthSnapshotRead)
    def trigger_net_worth_snapshot(db: Session = Depends(get_db)) -> NetWorthSnapshotRead:
        """Capture or update today's net worth snapshot."""
        return report_services.capture_daily_net_worth_snapshot(db)

    @application.get("/reports/monthly", response_model=MonthlyReportRead)
    def read_monthly_report(
        month: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> MonthlyReportRead:
        """Return monthly income/expense, comparison, budgets, goals, portfolio, and snapshots."""
        try:
            return report_services.get_monthly_report(db, month=month)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.get("/reports/net-worth", response_model=list[NetWorthSnapshotRead])
    def read_net_worth_history(
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[NetWorthSnapshotRead]:
        """List saved daily net worth snapshots chronologically."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            return report_services.list_net_worth_snapshots(
                db,
                start_date=parsed_start,
                end_date=parsed_end,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @application.get("/reports/export/transactions.csv")
    def download_transactions_csv(
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        account_id: int | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> StreamingResponse:
        """Export filtered ledger transactions as a CSV file."""
        parsed_start = _parse_optional_date(start_date, "start_date")
        parsed_end = _parse_optional_date(end_date, "end_date")
        try:
            csv_text = report_services.export_transactions_csv(
                db,
                start_date=parsed_start,
                end_date=parsed_end,
                account_id=account_id,
            )
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return StreamingResponse(
            io.BytesIO(csv_text.encode("utf-8")),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="transactions.csv"'},
        )

    @application.get("/reports/export/monthly.xlsx")
    def download_monthly_xlsx(
        month: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> StreamingResponse:
        """Export monthly summary, category expenses, transactions, and portfolio as XLSX."""
        try:
            resolved_month, xlsx_bytes = report_services.export_monthly_xlsx(db, month=month)
        except services.ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return StreamingResponse(
            io.BytesIO(xlsx_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="wealth_report_{resolved_month}.xlsx"'
            },
        )

    return application


app = create_app()
