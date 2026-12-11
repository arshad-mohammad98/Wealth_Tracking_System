"""APScheduler monitoring cycle, market-hours gating, and status reporting."""

import datetime
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.models import Setting, Stock, StockTrade
from backend.portfolio_services import (
    _replay_stock_trades,
    ensure_stock_rule,
    get_settings,
)
from backend.schemas import (
    DailyGoalJobResponse,
    MonitoringStatusRead,
    PriceRefreshResponse,
    StaleStockInfo,
)
from backend.services import budgets as budget_services
from backend.services import goals as goal_services
from backend.services import recurring as recurring_services
from backend.services import reports as report_services
from backend.services.notify import build_rule_alert_message, dispatch_and_log_alert
from backend.services.prices import PriceFetcher, refresh_all_prices
from backend.services.rules import evaluate_stop_loss_rule
from backend.time_utils import (
    IST,
    format_ist,
    is_market_hours,
    is_price_stale,
    utc_now_naive,
)

MONITOR_JOB_ID = "wealth_monitoring_job"
DAILY_GOAL_JOB_ID = "wealth_daily_goals_job"


def should_run_monitoring(
    now_utc: datetime.datetime,
    *,
    is_paused: bool,
) -> tuple[bool, str]:
    """Return whether scheduled monitoring should execute at now_utc."""
    if is_paused:
        return False, "Monitoring is paused."
    if not is_market_hours(now_utc):
        return False, "Outside market hours (Mon-Fri 09:15-15:30 Asia/Kolkata)."
    return True, "Within market hours."


def _upsert_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def evaluate_all_rules_and_notify(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> tuple[int, int]:
    """Evaluate active holdings against stop-loss/trailing/profit rules and send alerts."""
    ref_now = now_utc or utc_now_naive()
    stocks = (
        db.execute(select(Stock).where(Stock.is_active.is_(True)).order_by(Stock.id.asc()))
        .scalars()
        .all()
    )
    all_trades = db.execute(
        select(
            StockTrade.stock_id,
            StockTrade.trade_date,
            StockTrade.id,
            StockTrade.side,
            StockTrade.quantity,
            StockTrade.price,
            StockTrade.charges,
        ).order_by(StockTrade.trade_date.asc(), StockTrade.id.asc())
    ).all()

    trades_by_stock: dict[int, list[tuple[datetime.date, int, str, int, Any, Any]]] = {}
    for stock_id, t_date, t_id, side, qty, price, charges in all_trades:
        trades_by_stock.setdefault(stock_id, []).append((t_date, t_id, side, qty, price, charges))

    alerts_created = 0
    alerts_sent_ok = 0

    for stock in stocks:
        qty_held, avg_buy_price, invested_amount, _ = _replay_stock_trades(
            trades_by_stock.get(stock.id, [])
        )
        rule = ensure_stock_rule(db, stock)
        result = evaluate_stop_loss_rule(
            quantity_held=qty_held,
            avg_buy_price=avg_buy_price,
            current_price=stock.current_price,
            highest_price_since_buy=stock.highest_price_since_buy,
            stop_loss_pct=rule.stop_loss_pct,
            trailing_pct=rule.trailing_pct,
            profit_target_pct=rule.profit_target_pct,
            is_active=rule.is_active,
            cooldown_hours=rule.cooldown_hours,
            last_alerted_at=rule.last_alerted_at,
            price_updated_at=stock.price_updated_at,
            now_utc=ref_now,
        )
        if result.updated_highest_price != stock.highest_price_since_buy:
            stock.highest_price_since_buy = result.updated_highest_price

        if result.triggered and result.rule_type is not None:
            assert result.current_price is not None
            assert result.reference_price is not None
            assert result.change_pct is not None
            unrealized_rs = result.current_price * qty_held - invested_amount
            msg = build_rule_alert_message(
                stock_name=stock.name,
                symbol=stock.symbol,
                rule_type=result.rule_type,
                current_price=result.current_price,
                reference_price=result.reference_price,
                change_pct=result.change_pct,
                unrealized_pl_rs=unrealized_rs,
                now_utc=ref_now,
            )
            _, sent_ok, is_configured = dispatch_and_log_alert(
                db,
                stock=stock,
                rule_type=result.rule_type,
                trigger_price=result.current_price,
                reference_price=result.reference_price,
                change_pct=result.change_pct,
                message=msg,
                now_utc=ref_now,
            )
            alerts_created += 1
            if sent_ok:
                alerts_sent_ok += 1
                rule.last_alerted_at = ref_now
            elif not is_configured:
                # Local logging still obeys cooldown when Telegram credentials are omitted.
                rule.last_alerted_at = ref_now

    db.commit()
    return alerts_created, alerts_sent_ok


def run_monitoring_cycle(
    session_factory: sessionmaker[Session],
    *,
    force: bool = False,
    now_utc: datetime.datetime | None = None,
    fetcher: PriceFetcher | None = None,
) -> PriceRefreshResponse | None:
    """Run one monitoring cycle: check market hours/pause, fetch prices, evaluate rules."""
    ref_now = now_utc or utc_now_naive()
    with session_factory() as db:
        settings = get_settings(db)
        if not force:
            can_run, _reason = should_run_monitoring(ref_now, is_paused=settings.monitoring_paused)
            if not can_run:
                return None

        try:
            updated, skipped, errors, op_created, op_sent = refresh_all_prices(
                db, now_utc=ref_now, fetcher=fetcher
            )
            rule_created, rule_sent = evaluate_all_rules_and_notify(db, now_utc=ref_now)
            total_created = op_created + rule_created
            total_sent = op_sent + rule_sent
            _upsert_setting(db, "monitor_last_run_at", ref_now.isoformat())
            _upsert_setting(db, "monitor_last_success", "true" if not errors else "false")
            _upsert_setting(
                db,
                "monitor_last_message",
                f"Updated {len(updated)}, skipped {len(skipped)}, errors {len(errors)}, alerts {total_created}.",
            )
            db.commit()
            return PriceRefreshResponse(
                updated_symbols=updated,
                skipped_symbols=skipped,
                errors=errors,
                alerts_created=total_created,
                alerts_sent_ok=total_sent,
            )
        except Exception as exc:
            db.rollback()
            _upsert_setting(db, "monitor_last_run_at", ref_now.isoformat())
            _upsert_setting(db, "monitor_last_success", "false")
            _upsert_setting(db, "monitor_last_message", f"Cycle failed: {exc}")
            db.commit()
            raise


def run_daily_goal_job(
    session_factory: sessionmaker[Session],
    *,
    now_utc: datetime.datetime | None = None,
) -> DailyGoalJobResponse:
    """Execute daily goal checks, recurring occurrence generation, and Telegram reminders."""
    with session_factory() as db:
        settings = get_settings(db)
        goal_result = goal_services.run_daily_goal_checks(
            db,
            reminders_enabled=settings.goal_reminders_enabled,
            now_utc=now_utc,
        )
        rec_generated, rec_sent, rec_failed, rec_details = (
            recurring_services.run_daily_recurring_checks(
                db,
                reminders_enabled=settings.recurring_reminders_enabled,
                now_utc=now_utc,
            )
        )
        _budget_sent, _budget_failed, budget_details = (
            budget_services.check_and_dispatch_budget_and_balance_alerts(
                db,
                budget_alerts_enabled=settings.budget_alerts_enabled,
                now_utc=now_utc,
            )
        )
        snapshot = report_services.capture_daily_net_worth_snapshot(db, now_utc=now_utc)
        snapshot_detail = (
            f"Saved net worth snapshot for {snapshot.snapshot_date.isoformat()} "
            f"(Rs {snapshot.total:.2f})."
        )
        return DailyGoalJobResponse(
            ran_at=goal_result.ran_at,
            ran_at_ist=goal_result.ran_at_ist,
            reminders_enabled=goal_result.reminders_enabled,
            goals_checked=goal_result.goals_checked,
            completed_count=goal_result.completed_count,
            missed_count=goal_result.missed_count,
            reminders_sent=goal_result.reminders_sent,
            reminders_failed=goal_result.reminders_failed,
            recurring_reminders_enabled=settings.recurring_reminders_enabled,
            recurring_generated=rec_generated,
            recurring_reminders_sent=rec_sent,
            recurring_reminders_failed=rec_failed,
            details=[*goal_result.details, *rec_details, *budget_details, snapshot_detail],
        )


class MonitoringScheduler:
    """Manages APScheduler lifecycle for periodic market-hours price checks and daily goals."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory
        self.scheduler = BackgroundScheduler(timezone=IST)

    def start(self, interval_minutes: int) -> None:
        """Start the background scheduler with price monitoring and daily 09:00 IST goal checks."""
        if not self.scheduler.running:
            self.scheduler.add_job(
                run_monitoring_cycle,
                trigger=IntervalTrigger(minutes=max(1, interval_minutes), timezone=IST),
                id=MONITOR_JOB_ID,
                args=[self.session_factory],
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self.scheduler.add_job(
                run_daily_goal_job,
                trigger=CronTrigger(hour=9, minute=0, timezone=IST),
                id=DAILY_GOAL_JOB_ID,
                args=[self.session_factory],
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self.scheduler.start()

    def reschedule(self, interval_minutes: int) -> None:
        """Update the interval trigger on a running scheduler."""
        if self.scheduler.running:
            self.scheduler.reschedule_job(
                MONITOR_JOB_ID,
                trigger=IntervalTrigger(minutes=max(1, interval_minutes), timezone=IST),
            )

    def next_run_utc(self) -> datetime.datetime | None:
        """Return next scheduled job run time in naive UTC, if scheduled."""
        if not self.scheduler.running:
            return None
        job = self.scheduler.get_job(MONITOR_JOB_ID)
        if job is None or job.next_run_time is None:
            return None
        return job.next_run_time.astimezone(datetime.timezone.utc).replace(tzinfo=None)

    def stop(self) -> None:
        """Shut down the scheduler cleanly."""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)


def get_monitoring_status(
    db: Session,
    scheduler: MonitoringScheduler | None = None,
    *,
    now_utc: datetime.datetime | None = None,
) -> MonitoringStatusRead:
    """Return scheduler status, last/next run times, and stale active stocks."""
    ref_now = now_utc or utc_now_naive()
    settings = get_settings(db)

    last_run_raw = db.get(Setting, "monitor_last_run_at")
    last_ok_raw = db.get(Setting, "monitor_last_success")
    last_msg_raw = db.get(Setting, "monitor_last_message")

    last_run_dt: datetime.datetime | None = None
    if last_run_raw and last_run_raw.value:
        last_run_dt = datetime.datetime.fromisoformat(last_run_raw.value)

    last_success: bool | None = None
    if last_ok_raw and last_ok_raw.value in {"true", "false"}:
        last_success = last_ok_raw.value == "true"

    next_run_dt = scheduler.next_run_utc() if (scheduler and not settings.monitoring_paused) else None

    active_stocks = (
        db.execute(select(Stock).where(Stock.is_active.is_(True)).order_by(Stock.id.asc()))
        .scalars()
        .all()
    )
    stale_stocks = [
        StaleStockInfo(
            stock_id=s.id,
            symbol=s.symbol,
            name=s.name,
            yahoo_symbol=s.yahoo_symbol,
            price_updated_at=s.price_updated_at,
            price_updated_at_ist=format_ist(s.price_updated_at),
        )
        for s in active_stocks
        if is_price_stale(s.price_updated_at, ref_now)
    ]

    return MonitoringStatusRead(
        status="paused" if settings.monitoring_paused else "running",
        is_paused=settings.monitoring_paused,
        interval_minutes=settings.monitor_interval_minutes,
        market_hours_now=is_market_hours(ref_now),
        last_run_at=last_run_dt,
        last_run_at_ist=format_ist(last_run_dt),
        last_success=last_success,
        last_message=last_msg_raw.value if last_msg_raw else None,
        next_run_at=next_run_dt,
        next_run_at_ist=format_ist(next_run_dt),
        stale_stocks=stale_stocks,
    )
