"""Business logic for stocks, manual prices, stock trades, rules, holdings, P/L, and allocation."""

import datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.models import (
    Account,
    AlertLog,
    PriceHistory,
    Setting,
    Stock,
    StockTrade,
    StopLossRule,
)
from backend.schemas import (
    TWO_PLACES,
    AlertLogRead,
    PortfolioItemRead,
    PortfolioRead,
    PriceHistoryRead,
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
)
from backend.seed import DEFAULT_SETTINGS
from backend.services.ledger import (
    NotFoundError,
    ValidationError,
    _q,
    compute_single_account_balance,
)
from backend.services.rules import default_stop_loss_for_risk, evaluate_stop_loss_rule
from backend.time_utils import IST, UTC, format_ist, is_price_stale, utc_now_naive


def _target_pct_warning(db: Session) -> tuple[Decimal, str | None]:
    active_targets = (
        db.execute(select(Stock.target_pct).where(Stock.is_active.is_(True))).scalars().all()
    )
    total = _q(sum((Decimal(val) for val in active_targets), Decimal("0.00")))
    if total != Decimal("100.00"):
        return total, (
            f"Active stock target percentages sum to {total:.2f}% (expected 100.00%)."
        )
    return total, None


def _to_stock_read(stock: Stock, warning: str | None = None) -> StockRead:
    return StockRead(
        id=stock.id,
        symbol=stock.symbol,
        yahoo_symbol=stock.yahoo_symbol,
        name=stock.name,
        risk_tier=stock.risk_tier,  # type: ignore[arg-type]
        target_pct=_q(stock.target_pct),
        current_price=_q(stock.current_price) if stock.current_price is not None else None,
        highest_price_since_buy=(
            _q(stock.highest_price_since_buy)
            if stock.highest_price_since_buy is not None
            else None
        ),
        price_updated_at=stock.price_updated_at,
        price_updated_at_ist=format_ist(stock.price_updated_at),
        is_active=stock.is_active,
        warning=warning,
    )


def _to_rule_read(rule: StopLossRule, stock: Stock) -> StopLossRuleRead:
    return StopLossRuleRead(
        id=rule.id,
        stock_id=rule.stock_id,
        stock_symbol=stock.symbol,
        stock_name=stock.name,
        risk_tier=stock.risk_tier,  # type: ignore[arg-type]
        stop_loss_pct=_q(rule.stop_loss_pct),
        trailing_pct=_q(rule.trailing_pct) if rule.trailing_pct is not None else None,
        profit_target_pct=(
            _q(rule.profit_target_pct) if rule.profit_target_pct is not None else None
        ),
        is_active=rule.is_active,
        cooldown_hours=rule.cooldown_hours,
        last_alerted_at=rule.last_alerted_at,
        last_alerted_at_ist=format_ist(rule.last_alerted_at),
    )


def ensure_stock_rule(db: Session, stock: Stock) -> StopLossRule:
    """Return existing StopLossRule for stock or create default rule based on risk_tier."""
    rule = db.execute(
        select(StopLossRule).where(StopLossRule.stock_id == stock.id)
    ).scalar_one_or_none()
    if rule is None:
        rule = StopLossRule(
            stock_id=stock.id,
            stop_loss_pct=default_stop_loss_for_risk(stock.risk_tier),
            trailing_pct=None,
            profit_target_pct=None,
            is_active=True,
            cooldown_hours=24,
            last_alerted_at=None,
        )
        db.add(rule)
        db.flush()
    return rule


def get_stock_rule(db: Session, stock_id: int) -> StopLossRuleRead:
    """Return a stock's stop-loss rule, creating the risk-tier default if missing."""
    stock = db.get(Stock, stock_id)
    if stock is None:
        raise NotFoundError("Stock not found.")
    rule = ensure_stock_rule(db, stock)
    db.commit()
    db.refresh(rule)
    return _to_rule_read(rule, stock)


def upsert_stock_rule(
    db: Session,
    stock_id: int,
    payload: StopLossRuleUpdate,
) -> StopLossRuleRead:
    """Create or update a stock's stop-loss, trailing stop, and profit target rule."""
    stock = db.get(Stock, stock_id)
    if stock is None:
        raise NotFoundError("Stock not found.")

    rule = ensure_stock_rule(db, stock)
    rule.stop_loss_pct = _q(payload.stop_loss_pct)
    rule.trailing_pct = _q(payload.trailing_pct) if payload.trailing_pct is not None else None
    rule.profit_target_pct = (
        _q(payload.profit_target_pct) if payload.profit_target_pct is not None else None
    )
    rule.is_active = payload.is_active
    rule.cooldown_hours = payload.cooldown_hours
    db.commit()
    db.refresh(rule)
    return _to_rule_read(rule, stock)


def reset_rule_cooldown(db: Session, rule_id: int) -> StopLossRuleRead:
    """Clear last_alerted_at on a rule so future triggers can fire immediately."""
    rule = db.get(StopLossRule, rule_id)
    if rule is None:
        raise NotFoundError("Stop-loss rule not found.")
    stock = db.get(Stock, rule.stock_id)
    assert stock is not None
    rule.last_alerted_at = None
    db.commit()
    db.refresh(rule)
    return _to_rule_read(rule, stock)


def list_stocks(db: Session, *, active_only: bool = False) -> list[StockRead]:
    """Return tracked stocks ordered by active status then ID."""
    stmt = select(Stock).order_by(Stock.is_active.desc(), Stock.id.asc())
    if active_only:
        stmt = stmt.where(Stock.is_active.is_(True))
    stocks = db.execute(stmt).scalars().all()
    _, warning = _target_pct_warning(db)
    return [_to_stock_read(stock, warning=warning) for stock in stocks]


def create_stock(db: Session, payload: StockCreate) -> StockRead:
    """Register a new tracked stock with default stop-loss rule for its risk tier."""
    existing = db.execute(select(Stock).where(Stock.symbol == payload.symbol)).scalar_one_or_none()
    if existing is not None:
        raise ValidationError(f"Stock with symbol '{payload.symbol}' already exists.")

    now = utc_now_naive() if payload.current_price is not None else None
    stock = Stock(
        symbol=payload.symbol,
        yahoo_symbol=payload.yahoo_symbol,
        name=payload.name,
        risk_tier=payload.risk_tier,
        target_pct=_q(payload.target_pct),
        current_price=_q(payload.current_price) if payload.current_price is not None else None,
        highest_price_since_buy=None,
        price_updated_at=now,
        is_active=payload.is_active,
    )
    db.add(stock)
    db.flush()
    ensure_stock_rule(db, stock)
    if stock.current_price is not None and now is not None:
        db.add(PriceHistory(stock_id=stock.id, price=stock.current_price, fetched_at=now))
    db.commit()
    db.refresh(stock)

    _, warning = _target_pct_warning(db)
    return _to_stock_read(stock, warning=warning)


def update_stock(db: Session, stock_id: int, payload: StockUpdate) -> StockRead:
    """Update stock metadata and target allocation; warns if active target_pct sum != 100."""
    stock = db.get(Stock, stock_id)
    if stock is None:
        raise NotFoundError("Stock not found.")

    if payload.symbol != stock.symbol:
        conflict = db.execute(
            select(Stock).where(Stock.symbol == payload.symbol, Stock.id != stock_id)
        ).scalar_one_or_none()
        if conflict is not None:
            raise ValidationError(f"Stock with symbol '{payload.symbol}' already exists.")

    stock.symbol = payload.symbol
    stock.yahoo_symbol = payload.yahoo_symbol
    stock.name = payload.name
    stock.risk_tier = payload.risk_tier
    stock.target_pct = _q(payload.target_pct)
    stock.is_active = payload.is_active
    db.commit()
    db.refresh(stock)

    _, warning = _target_pct_warning(db)
    return _to_stock_read(stock, warning=warning)


def update_stock_price(db: Session, stock_id: int, payload: StockPriceUpdate) -> StockRead:
    """Manually update a stock's current price, history, and highest_price_since_buy."""
    stock = db.get(Stock, stock_id)
    if stock is None:
        raise NotFoundError("Stock not found.")

    now = utc_now_naive()
    new_price = _q(payload.current_price)
    stock.current_price = new_price
    stock.price_updated_at = now
    db.add(PriceHistory(stock_id=stock.id, price=new_price, fetched_at=now))

    rows = db.execute(
        select(
            StockTrade.trade_date,
            StockTrade.id,
            StockTrade.side,
            StockTrade.quantity,
            StockTrade.price,
            StockTrade.charges,
        )
        .where(StockTrade.stock_id == stock_id)
        .order_by(StockTrade.trade_date.asc(), StockTrade.id.asc())
    ).all()
    qty_held, _, _, _ = _replay_stock_trades(list(rows))
    if qty_held > 0:
        if stock.highest_price_since_buy is None or new_price > stock.highest_price_since_buy:
            stock.highest_price_since_buy = new_price

    db.commit()
    db.refresh(stock)

    _, warning = _target_pct_warning(db)
    return _to_stock_read(stock, warning=warning)


def get_settings(db: Session) -> SettingsRead:
    """Return portfolio and monitoring settings from the settings table."""
    budget_row = db.get(Setting, "portfolio_budget")
    drift_row = db.get(Setting, "drift_threshold")
    interval_row = db.get(Setting, "monitor_interval_minutes")
    paused_row = db.get(Setting, "monitoring_paused")
    goal_reminders_row = db.get(Setting, "goal_reminders_enabled")
    recurring_reminders_row = db.get(Setting, "recurring_reminders_enabled")
    min_trade_row = db.get(Setting, "min_trade_value")
    charges_row = db.get(Setting, "estimated_charges_pct")
    budget_alerts_row = db.get(Setting, "budget_alerts_enabled")

    budget_val = Decimal(budget_row.value if budget_row else DEFAULT_SETTINGS["portfolio_budget"])
    drift_val = Decimal(drift_row.value if drift_row else DEFAULT_SETTINGS["drift_threshold"])
    interval_val = int(
        interval_row.value if interval_row else DEFAULT_SETTINGS["monitor_interval_minutes"]
    )
    paused_val = (
        paused_row.value if paused_row else DEFAULT_SETTINGS["monitoring_paused"]
    ).lower() == "true"
    goal_reminders_val = (
        goal_reminders_row.value
        if goal_reminders_row
        else DEFAULT_SETTINGS["goal_reminders_enabled"]
    ).lower() == "true"
    recurring_reminders_val = (
        recurring_reminders_row.value
        if recurring_reminders_row
        else DEFAULT_SETTINGS["recurring_reminders_enabled"]
    ).lower() == "true"
    min_trade_val = Decimal(
        min_trade_row.value if min_trade_row else DEFAULT_SETTINGS["min_trade_value"]
    )
    charges_val = Decimal(
        charges_row.value if charges_row else DEFAULT_SETTINGS["estimated_charges_pct"]
    )
    budget_alerts_val = (
        budget_alerts_row.value
        if budget_alerts_row
        else DEFAULT_SETTINGS["budget_alerts_enabled"]
    ).lower() == "true"

    return SettingsRead(
        portfolio_budget=_q(budget_val),
        drift_threshold=_q(drift_val),
        monitor_interval_minutes=interval_val,
        monitoring_paused=paused_val,
        goal_reminders_enabled=goal_reminders_val,
        recurring_reminders_enabled=recurring_reminders_val,
        min_trade_value=_q(min_trade_val),
        estimated_charges_pct=_q(charges_val),
        budget_alerts_enabled=budget_alerts_val,
    )


def update_settings(db: Session, payload: SettingsUpdate) -> SettingsRead:
    """Update portfolio and/or monitoring settings in the settings table."""
    updates: dict[str, str] = {}
    if payload.portfolio_budget is not None:
        updates["portfolio_budget"] = f"{_q(payload.portfolio_budget):.2f}"
    if payload.drift_threshold is not None:
        updates["drift_threshold"] = f"{_q(payload.drift_threshold):.2f}"
    if payload.monitor_interval_minutes is not None:
        updates["monitor_interval_minutes"] = str(payload.monitor_interval_minutes)
    if payload.monitoring_paused is not None:
        updates["monitoring_paused"] = "true" if payload.monitoring_paused else "false"
    if payload.goal_reminders_enabled is not None:
        updates["goal_reminders_enabled"] = (
            "true" if payload.goal_reminders_enabled else "false"
        )
    if payload.recurring_reminders_enabled is not None:
        updates["recurring_reminders_enabled"] = (
            "true" if payload.recurring_reminders_enabled else "false"
        )
    if payload.min_trade_value is not None:
        updates["min_trade_value"] = f"{_q(payload.min_trade_value):.2f}"
    if payload.estimated_charges_pct is not None:
        updates["estimated_charges_pct"] = f"{_q(payload.estimated_charges_pct):.2f}"
    if payload.budget_alerts_enabled is not None:
        updates["budget_alerts_enabled"] = (
            "true" if payload.budget_alerts_enabled else "false"
        )

    for key, val in updates.items():
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=val))
        else:
            row.value = val

    db.commit()
    return get_settings(db)


def _compute_broker_cash(db: Session, *, lock_rows: bool = False) -> Decimal:
    """Compute Broker Account cash balance after all stock trade cash flows."""
    stmt = select(Account).where(Account.type == "broker").order_by(Account.id.asc())
    if lock_rows:
        stmt = stmt.with_for_update()
    broker_accounts = db.execute(stmt).scalars().all()
    if not broker_accounts:
        raise NotFoundError("Broker Account not found.")

    total = Decimal("0.00")
    for idx, acc in enumerate(broker_accounts):
        if idx == 0:
            total += compute_single_account_balance(db, acc, lock_rows=lock_rows)
        else:
            total += acc.opening_balance
    return _q(total)


def _replay_stock_trades(
    trades: list[tuple[datetime.date, int, str, int, Decimal, Decimal]],
) -> tuple[int, Decimal, Decimal, Decimal]:
    """Replay trades chronologically (trade_date, id, side, qty, price, charges).

    Returns (quantity_held, average_buy_price, invested_amount, realized_pl).
    Raises ValidationError if held quantity ever becomes negative.
    """
    qty_held = 0
    cost_basis = Decimal("0")
    realized_pl = Decimal("0")

    for trade_date, _trade_id, side, quantity, price, charges in trades:
        unit_price = _q(price)
        fee = _q(charges)
        if side == "buy":
            cost_basis += Decimal(quantity) * unit_price + fee
            qty_held += quantity
        elif side == "sell":
            if quantity > qty_held:
                raise ValidationError(
                    f"Cannot sell {quantity} shares on {trade_date.isoformat()}: "
                    f"only {qty_held} held."
                )
            avg_cost_at_time = cost_basis / Decimal(qty_held)
            realized_pl += (unit_price - avg_cost_at_time) * Decimal(quantity) - fee
            cost_basis -= avg_cost_at_time * Decimal(quantity)
            qty_held -= quantity
            if qty_held == 0:
                cost_basis = Decimal("0")

    if qty_held > 0:
        avg_buy_price = (cost_basis / Decimal(qty_held)).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        invested_amount = cost_basis.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    else:
        avg_buy_price = Decimal("0.00")
        invested_amount = Decimal("0.00")

    return qty_held, avg_buy_price, invested_amount, realized_pl.quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


def _to_trade_read(trade: StockTrade) -> StockTradeRead:
    gross = Decimal(trade.quantity) * _q(trade.price)
    fee = _q(trade.charges)
    total_amount = _q(gross + fee) if trade.side == "buy" else _q(gross - fee)
    return StockTradeRead(
        id=trade.id,
        stock_id=trade.stock_id,
        stock_symbol=trade.stock.symbol,
        stock_name=trade.stock.name,
        side=trade.side,  # type: ignore[arg-type]
        trade_date=trade.trade_date,
        quantity=trade.quantity,
        price=_q(trade.price),
        charges=fee,
        total_amount=total_amount,
        note=trade.note,
        created_at=trade.created_at,
    )


def create_stock_trade(db: Session, payload: StockTradeCreate) -> StockTradeRead:
    """Atomically validate broker cash/qty, update highest_price_since_buy, and insert trade."""
    price = _q(payload.price)
    charges = _q(payload.charges)

    try:
        broker_cash = _compute_broker_cash(db, lock_rows=True)
        stock = db.execute(
            select(Stock).where(Stock.id == payload.stock_id).with_for_update()
        ).scalar_one_or_none()
        if stock is None or not stock.is_active:
            raise NotFoundError("Stock not found or inactive.")

        if payload.side == "buy":
            total_cost = _q(Decimal(payload.quantity) * price + charges)
            if total_cost > broker_cash:
                raise ValidationError(
                    f"Insufficient Broker cash for {stock.symbol} purchase: "
                    f"available Rs {broker_cash:.2f}, required Rs {total_cost:.2f}."
                )

        existing_rows = db.execute(
            select(
                StockTrade.trade_date,
                StockTrade.id,
                StockTrade.side,
                StockTrade.quantity,
                StockTrade.price,
                StockTrade.charges,
            )
            .where(StockTrade.stock_id == payload.stock_id)
            .order_by(StockTrade.trade_date.asc(), StockTrade.id.asc())
            .with_for_update()
        ).all()

        held_before, _, _, _ = _replay_stock_trades(list(existing_rows))

        simulated = list(existing_rows)
        simulated.append(
            (payload.trade_date, 10**12, payload.side, payload.quantity, price, charges)
        )
        simulated.sort(key=lambda row: (row[0], row[1]))
        try:
            held_after, _, _, _ = _replay_stock_trades(simulated)
        except ValidationError as exc:
            if payload.side == "sell":
                raise ValidationError(
                    f"Cannot sell {payload.quantity} shares of {stock.symbol}: "
                    f"only {held_before} held."
                ) from exc
            raise

        if payload.side == "buy":
            if held_before == 0:
                # Reset highest_price_since_buy when opening a new position on a closed stock.
                stock.highest_price_since_buy = price
            elif stock.highest_price_since_buy is None or price > stock.highest_price_since_buy:
                stock.highest_price_since_buy = price
        elif payload.side == "sell" and held_after == 0:
            stock.highest_price_since_buy = None

        trade = StockTrade(
            stock_id=payload.stock_id,
            side=payload.side,
            trade_date=payload.trade_date,
            quantity=payload.quantity,
            price=price,
            charges=charges,
            note=payload.note,
        )
        db.add(trade)
        db.commit()
    except Exception:
        db.rollback()
        raise

    created = db.execute(
        select(StockTrade)
        .options(joinedload(StockTrade.stock))
        .where(StockTrade.id == trade.id)
    ).scalar_one()
    return _to_trade_read(created)


def list_stock_trades(
    db: Session,
    *,
    stock_id: int | None = None,
    side: str | None = None,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> list[StockTradeRead]:
    """List stock trades matching filters ordered newest first."""
    if start_date and end_date and start_date > end_date:
        raise ValidationError("start_date cannot be after end_date.")

    stmt = (
        select(StockTrade)
        .options(joinedload(StockTrade.stock))
        .order_by(StockTrade.trade_date.desc(), StockTrade.id.desc())
    )
    if stock_id is not None:
        stmt = stmt.where(StockTrade.stock_id == stock_id)
    if side is not None:
        stmt = stmt.where(StockTrade.side == side)
    if start_date is not None:
        stmt = stmt.where(StockTrade.trade_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(StockTrade.trade_date <= end_date)

    rows = db.execute(stmt).scalars().all()
    return [_to_trade_read(row) for row in rows]


def delete_stock_trade(db: Session, trade_id: int) -> None:
    """Atomically delete a stock trade if held quantity and broker cash stay non-negative."""
    try:
        broker_cash = _compute_broker_cash(db, lock_rows=True)

        trade = db.execute(
            select(StockTrade).where(StockTrade.id == trade_id).with_for_update()
        ).scalar_one_or_none()
        if trade is None:
            raise NotFoundError("Stock trade not found.")

        stock = db.execute(
            select(Stock).where(Stock.id == trade.stock_id).with_for_update()
        ).scalar_one()

        gross = Decimal(trade.quantity) * _q(trade.price)
        fee = _q(trade.charges)
        trade_cash_effect = -(gross + fee) if trade.side == "buy" else (gross - fee)
        projected_cash = _q(broker_cash - trade_cash_effect)
        if projected_cash < Decimal("0.00"):
            raise ValidationError(
                f"Cannot delete trade #{trade.id}: doing so would make Broker cash "
                f"negative (Rs {projected_cash:.2f})."
            )

        remaining_rows = db.execute(
            select(
                StockTrade.trade_date,
                StockTrade.id,
                StockTrade.side,
                StockTrade.quantity,
                StockTrade.price,
                StockTrade.charges,
            )
            .where(StockTrade.stock_id == trade.stock_id, StockTrade.id != trade_id)
            .order_by(StockTrade.trade_date.asc(), StockTrade.id.asc())
            .with_for_update()
        ).all()
        try:
            held_after, _, _, _ = _replay_stock_trades(list(remaining_rows))
        except ValidationError as exc:
            raise ValidationError(
                f"Cannot delete trade #{trade.id} for {stock.symbol}: {exc}"
            ) from exc

        if held_after == 0:
            stock.highest_price_since_buy = None
        elif stock.highest_price_since_buy is None:
            max_buy = max(
                (_q(row[4]) for row in remaining_rows if row[2] == "buy"),
                default=None,
            )
            if stock.current_price is not None and max_buy is not None:
                stock.highest_price_since_buy = max(_q(stock.current_price), max_buy)
            else:
                stock.highest_price_since_buy = max_buy

        db.delete(trade)
        db.commit()
    except Exception:
        db.rollback()
        raise


def compute_holdings_valuation(db: Session) -> Decimal:
    """Compute total holdings valuation (current_value if price set, else invested_amount)."""
    stocks = db.execute(select(Stock)).scalars().all()
    if not stocks:
        return Decimal("0.00")

    trades = db.execute(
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

    trades_by_stock: dict[int, list[tuple[datetime.date, int, str, int, Decimal, Decimal]]] = {}
    for stock_id, t_date, t_id, side, qty, price, charges in trades:
        trades_by_stock.setdefault(stock_id, []).append((t_date, t_id, side, qty, price, charges))

    total = Decimal("0.00")
    for stock in stocks:
        qty_held, _, invested_amount, _ = _replay_stock_trades(trades_by_stock.get(stock.id, []))
        if qty_held <= 0:
            continue
        if stock.current_price is not None:
            total += _q(Decimal(qty_held) * _q(stock.current_price))
        else:
            total += invested_amount

    return _q(total)


def list_price_history(
    db: Session,
    *,
    stock_id: int | None = None,
) -> list[PriceHistoryRead]:
    """Return historical prices ordered chronologically."""
    stmt = (
        select(PriceHistory)
        .options(joinedload(PriceHistory.stock))
        .order_by(PriceHistory.fetched_at.asc(), PriceHistory.id.asc())
    )
    if stock_id is not None:
        if db.get(Stock, stock_id) is None:
            raise NotFoundError("Stock not found.")
        stmt = stmt.where(PriceHistory.stock_id == stock_id)

    rows = db.execute(stmt).scalars().all()
    return [
        PriceHistoryRead(
            id=row.id,
            stock_id=row.stock_id,
            symbol=row.stock.symbol,
            price=_q(row.price),
            fetched_at=row.fetched_at,
            fetched_at_ist=format_ist(row.fetched_at) or "",
        )
        for row in rows
    ]


def list_alerts(
    db: Session,
    *,
    stock_id: int | None = None,
    rule_type: str | None = None,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> list[AlertLogRead]:
    """List alert logs newest first with optional filters (dates interpreted in IST)."""
    if start_date and end_date and start_date > end_date:
        raise ValidationError("start_date cannot be after end_date.")

    stmt = (
        select(AlertLog)
        .options(joinedload(AlertLog.stock))
        .order_by(AlertLog.created_at.desc(), AlertLog.id.desc())
    )
    if stock_id is not None:
        stmt = stmt.where(AlertLog.stock_id == stock_id)
    if rule_type is not None:
        stmt = stmt.where(AlertLog.rule_type == rule_type)
    if start_date is not None:
        start_ist = datetime.datetime.combine(start_date, datetime.time.min, tzinfo=IST)
        start_utc_naive = start_ist.astimezone(UTC).replace(tzinfo=None)
        stmt = stmt.where(AlertLog.created_at >= start_utc_naive)
    if end_date is not None:
        end_next_ist = datetime.datetime.combine(
            end_date + datetime.timedelta(days=1),
            datetime.time.min,
            tzinfo=IST,
        )
        end_utc_naive = end_next_ist.astimezone(UTC).replace(tzinfo=None)
        stmt = stmt.where(AlertLog.created_at < end_utc_naive)

    rows = db.execute(stmt).scalars().all()
    return [
        AlertLogRead(
            id=row.id,
            stock_id=row.stock_id,
            stock_symbol=row.stock.symbol,
            stock_name=row.stock.name,
            rule_type=row.rule_type,  # type: ignore[arg-type]
            trigger_price=_q(row.trigger_price) if row.trigger_price is not None else None,
            reference_price=_q(row.reference_price) if row.reference_price is not None else None,
            change_pct=_q(row.change_pct) if row.change_pct is not None else None,
            message=row.message,
            sent_ok=row.sent_ok,
            created_at=row.created_at,
            created_at_ist=format_ist(row.created_at) or "",
        )
        for row in rows
    ]


def get_portfolio(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> PortfolioRead:
    """Compute portfolio holdings, P/L, allocation, drift, affordability, and rule status."""
    ref_now = now_utc or utc_now_naive()
    settings = get_settings(db)
    broker_cash = _compute_broker_cash(db, lock_rows=False)
    total_target_pct, target_warning = _target_pct_warning(db)

    stocks = db.execute(select(Stock).order_by(Stock.id.asc())).scalars().all()
    trades = db.execute(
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
    rules_by_stock = {
        rule.stock_id: rule
        for rule in db.execute(select(StopLossRule)).scalars().all()
    }

    trades_by_stock: dict[int, list[tuple[datetime.date, int, str, int, Decimal, Decimal]]] = {}
    for stock_id, t_date, t_id, side, qty, price, charges in trades:
        trades_by_stock.setdefault(stock_id, []).append((t_date, t_id, side, qty, price, charges))

    computed_rows: list[dict[str, object]] = []
    total_invested = Decimal("0.00")
    total_valuation = Decimal("0.00")
    total_realized_pl = Decimal("0.00")

    for stock in stocks:
        qty_held, avg_buy_price, invested_amount, realized_pl = _replay_stock_trades(
            trades_by_stock.get(stock.id, [])
        )
        if not stock.is_active and qty_held == 0 and realized_pl == Decimal("0.00"):
            continue

        rule = rules_by_stock.get(stock.id) or ensure_stock_rule(db, stock)
        cur_price = _q(stock.current_price) if stock.current_price is not None else None
        if cur_price is not None:
            current_value: Decimal | None = _q(Decimal(qty_held) * cur_price)
            unrealized_pl: Decimal | None = _q(current_value - invested_amount)
            unrealized_pl_pct: Decimal | None = (
                _q((unrealized_pl / invested_amount) * Decimal("100"))
                if invested_amount > Decimal("0.00")
                else Decimal("0.00")
            )
            effective_value = current_value
        else:
            current_value = None
            unrealized_pl = None
            unrealized_pl_pct = None
            effective_value = invested_amount

        rule_eval = evaluate_stop_loss_rule(
            quantity_held=qty_held,
            avg_buy_price=avg_buy_price,
            current_price=cur_price,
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

        if cur_price is None or stock.price_updated_at is None:
            freshness = "MISSING"
            stale_flag = True
        elif is_price_stale(stock.price_updated_at, ref_now):
            freshness = "STALE"
            stale_flag = True
        else:
            freshness = "FRESH"
            stale_flag = False

        total_invested += invested_amount
        total_valuation += effective_value
        total_realized_pl += realized_pl

        computed_rows.append(
            {
                "stock": stock,
                "qty_held": qty_held,
                "avg_buy_price": avg_buy_price,
                "cur_price": cur_price,
                "invested_amount": invested_amount,
                "current_value": current_value,
                "unrealized_pl": unrealized_pl,
                "unrealized_pl_pct": unrealized_pl_pct,
                "realized_pl": realized_pl,
                "effective_value": effective_value,
                "rule_eval": rule_eval,
                "freshness": freshness,
                "stale_flag": stale_flag,
            }
        )

    db.commit()

    items: list[PortfolioItemRead] = []
    for row in computed_rows:
        stock = row["stock"]
        assert isinstance(stock, Stock)
        effective_value = row["effective_value"]
        assert isinstance(effective_value, Decimal)
        cur_price = row["cur_price"]
        assert cur_price is None or isinstance(cur_price, Decimal)
        rule_eval = row["rule_eval"]

        target_pct = _q(stock.target_pct)
        if total_valuation > Decimal("0.00"):
            actual_pct = _q((effective_value / total_valuation) * Decimal("100"))
        else:
            actual_pct = Decimal("0.00")
        drift_pct = _q(actual_pct - target_pct)
        drift_flag = bool(stock.is_active and abs(drift_pct) > settings.drift_threshold)

        target_amount = _q(settings.portfolio_budget * target_pct / Decimal("100"))
        if cur_price is not None and cur_price > Decimal("0.00"):
            shares_possible = int(target_amount // cur_price)
            affordability_cost = _q(Decimal(shares_possible) * cur_price)
            leftover_cash = _q(target_amount - affordability_cost)
            not_affordable = shares_possible == 0
            affordability_status = "NOT AFFORDABLE" if not_affordable else "AFFORDABLE"
        else:
            shares_possible = None
            affordability_cost = None
            leftover_cash = None
            not_affordable = False
            affordability_status = "PRICE NOT SET"

        items.append(
            PortfolioItemRead(
                stock_id=stock.id,
                symbol=stock.symbol,
                yahoo_symbol=stock.yahoo_symbol,
                name=stock.name,
                risk_tier=stock.risk_tier,  # type: ignore[arg-type]
                is_active=stock.is_active,
                quantity_held=row["qty_held"],  # type: ignore[arg-type]
                average_buy_price=row["avg_buy_price"],  # type: ignore[arg-type]
                current_price=cur_price,
                highest_price_since_buy=(
                    _q(stock.highest_price_since_buy)
                    if stock.highest_price_since_buy is not None
                    else None
                ),
                price_updated_at=stock.price_updated_at,
                price_updated_at_ist=format_ist(stock.price_updated_at),
                price_freshness=row["freshness"],  # type: ignore[arg-type]
                is_price_stale=row["stale_flag"],  # type: ignore[arg-type]
                invested_amount=row["invested_amount"],  # type: ignore[arg-type]
                current_value=row["current_value"],  # type: ignore[arg-type]
                unrealized_pl=row["unrealized_pl"],  # type: ignore[arg-type]
                unrealized_pl_pct=row["unrealized_pl_pct"],  # type: ignore[arg-type]
                realized_pl=row["realized_pl"],  # type: ignore[arg-type]
                target_pct=target_pct,
                actual_pct=actual_pct,
                drift_pct=drift_pct,
                drift_flag=drift_flag,
                target_amount=target_amount,
                shares_possible=shares_possible,
                affordability_cost=affordability_cost,
                leftover_cash=leftover_cash,
                not_affordable=not_affordable,
                affordability_status=affordability_status,
                stop_loss_price=rule_eval.stop_loss_price,  # type: ignore[attr-defined]
                distance_to_stop_pct=rule_eval.distance_to_stop_pct,  # type: ignore[attr-defined]
                rule_status=rule_eval.status,  # type: ignore[attr-defined, arg-type]
            )
        )

    total_invested_q = _q(total_invested)
    total_valuation_q = _q(total_valuation)
    total_unrealized_pl = _q(total_valuation_q - total_invested_q)
    total_unrealized_pl_pct = (
        _q((total_unrealized_pl / total_invested_q) * Decimal("100"))
        if total_invested_q > Decimal("0.00")
        else Decimal("0.00")
    )

    return PortfolioRead(
        portfolio_budget=settings.portfolio_budget,
        drift_threshold=settings.drift_threshold,
        total_target_pct=total_target_pct,
        target_pct_warning=target_warning,
        broker_cash=broker_cash,
        total_invested=total_invested_q,
        total_current_value=total_valuation_q,
        total_unrealized_pl=total_unrealized_pl,
        total_unrealized_pl_pct=total_unrealized_pl_pct,
        total_realized_pl=_q(total_realized_pl),
        items=items,
    )
