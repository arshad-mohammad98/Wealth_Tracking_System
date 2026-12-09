"""Live price fetching via yfinance with validation and price history persistence."""

from collections.abc import Callable
import datetime
from decimal import Decimal, ROUND_HALF_UP
import math

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session
import yfinance as yf

from backend.models import PriceHistory, Setting, Stock, StockTrade
from backend.schemas import TWO_PLACES
from backend.services.notify import (
    build_health_alert_message,
    dispatch_and_log_alert,
    has_operational_alert_today,
)
from backend.time_utils import is_market_hours, is_price_stale, utc_now_naive

PriceFetcher = Callable[[list[str]], tuple[dict[str, Decimal], dict[str, str]]]

MAX_SINGLE_JUMP_PCT = Decimal("30.00")
CONFIRM_TOLERANCE_PCT = Decimal("5.00")
CONSECUTIVE_FAILURE_ALERT_THRESHOLD = 3


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _to_decimal_price(raw_val: object) -> Decimal | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, Decimal):
        return _q(raw_val) if raw_val.is_finite() else None
    try:
        flt = float(raw_val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(flt):
        return None
    return Decimal(f"{flt:.2f}")


def _extract_last_close(frame: pd.DataFrame) -> Decimal | None:
    if frame is None or frame.empty or "Close" not in frame.columns:
        return None
    series = frame["Close"].dropna()
    if series.empty:
        return None
    return _to_decimal_price(series.iloc[-1])


def fetch_latest_prices_from_yfinance(
    yahoo_symbols: list[str],
    *,
    timeout: float = 10.0,
) -> tuple[dict[str, Decimal], dict[str, str]]:
    """Batch-fetch latest prices via yfinance without crashing on bad symbols."""
    cleaned = sorted({sym.strip().upper() for sym in yahoo_symbols if sym and sym.strip()})
    if not cleaned:
        return {}, {}

    prices: dict[str, Decimal] = {}
    errors: dict[str, str] = {}

    try:
        data = yf.download(
            tickers=cleaned,
            period="5d",
            interval="1d",
            progress=False,
            group_by="ticker",
            auto_adjust=False,
            threads=True,
            timeout=timeout,
        )
    except Exception as exc:
        return {}, {sym: f"yfinance batch request failed: {exc}" for sym in cleaned}

    if data is None or data.empty:
        return {}, {sym: "No price data returned by yfinance." for sym in cleaned}

    is_multi = isinstance(data.columns, pd.MultiIndex)
    for sym in cleaned:
        try:
            price: Decimal | None = None
            if is_multi:
                level0 = data.columns.get_level_values(0)
                level1 = data.columns.get_level_values(1)
                if sym in level0:
                    price = _extract_last_close(data[sym])
                elif "Close" in level0 and sym in level1:
                    close_series = data["Close"][sym].dropna()
                    if not close_series.empty:
                        price = _to_decimal_price(close_series.iloc[-1])
            elif len(cleaned) == 1:
                price = _extract_last_close(data)

            if price is None:
                errors[sym] = "Missing or non-finite Close price."
            else:
                prices[sym] = price
        except Exception as exc:
            errors[sym] = f"Failed to parse price for {sym}: {exc}"

    return prices, errors


def _get_setting(db: Session, key: str) -> str | None:
    row = db.get(Setting, key)
    return row.value if row is not None else None


def _set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def _delete_setting(db: Session, key: str) -> None:
    row = db.get(Setting, key)
    if row is not None:
        db.delete(row)


def _increment_fail_count(db: Session, stock_id: int) -> int:
    key = f"fetch_fail_count:{stock_id}"
    current = int(_get_setting(db, key) or "0")
    updated = current + 1
    _set_setting(db, key, str(updated))
    return updated


def _reset_fail_count(db: Session, stock_id: int) -> None:
    _set_setting(db, f"fetch_fail_count:{stock_id}", "0")


def _held_quantities_by_stock(db: Session) -> dict[int, int]:
    rows = db.execute(select(StockTrade.stock_id, StockTrade.side, StockTrade.quantity)).all()
    quantities: dict[int, int] = {}
    for stock_id, side, qty in rows:
        delta = qty if side == "buy" else -qty
        quantities[stock_id] = quantities.get(stock_id, 0) + delta
    return quantities


def _save_valid_price(
    db: Session,
    stock: Stock,
    new_price: Decimal,
    qty_held: int,
    now_utc: datetime.datetime,
) -> None:
    stock.current_price = new_price
    stock.price_updated_at = now_utc
    if qty_held > 0:
        if stock.highest_price_since_buy is None or new_price > stock.highest_price_since_buy:
            stock.highest_price_since_buy = new_price
    db.add(PriceHistory(stock_id=stock.id, price=new_price, fetched_at=now_utc))
    _delete_setting(db, f"pending_price:{stock.id}")
    _reset_fail_count(db, stock.id)


def refresh_all_prices(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
    fetcher: PriceFetcher | None = None,
) -> tuple[list[str], dict[str, str], dict[str, str], int, int]:
    """Fetch and validate live prices for held and target active stocks.

    Returns (updated_symbols, skipped_symbols, errors, health_alerts_created, health_alerts_sent).
    """
    ref_now = now_utc or utc_now_naive()
    held_map = _held_quantities_by_stock(db)
    active_stocks = (
        db.execute(select(Stock).where(Stock.is_active.is_(True)).order_by(Stock.id.asc()))
        .scalars()
        .all()
    )

    candidates: list[Stock] = []
    skipped: dict[str, str] = {}
    errors: dict[str, str] = {}
    updated_symbols: list[str] = []
    health_alerts_created = 0
    health_alerts_sent = 0

    for stock in active_stocks:
        qty_held = held_map.get(stock.id, 0)
        if qty_held <= 0 and stock.target_pct <= Decimal("0.00"):
            continue
        if not stock.yahoo_symbol:
            skipped[stock.symbol] = "No yahoo_symbol configured."
            continue
        candidates.append(stock)

    yahoo_symbols = [s.yahoo_symbol for s in candidates if s.yahoo_symbol]
    fetch_fn = fetcher or fetch_latest_prices_from_yfinance
    fetched_prices, fetch_errors = fetch_fn(yahoo_symbols) if yahoo_symbols else ({}, {})

    market_open = is_market_hours(ref_now)

    for stock in candidates:
        assert stock.yahoo_symbol is not None
        qty_held = held_map.get(stock.id, 0)
        ys = stock.yahoo_symbol

        if ys in fetch_errors:
            err_msg = fetch_errors[ys]
            errors[stock.symbol] = err_msg
            if market_open:
                fail_count = _increment_fail_count(db, stock.id)
                if fail_count >= CONSECUTIVE_FAILURE_ALERT_THRESHOLD and not has_operational_alert_today(
                    db, stock.id, now_utc=ref_now
                ):
                    rule_type = (
                        "price_stale"
                        if is_price_stale(stock.price_updated_at, ref_now)
                        else "fetch_error"
                    )
                    msg = build_health_alert_message(
                        stock_name=stock.name,
                        symbol=stock.symbol,
                        rule_type=rule_type,
                        detail=f"Failed {fail_count} consecutive cycles: {err_msg}",
                        now_utc=ref_now,
                    )
                    _, sent_ok, _ = dispatch_and_log_alert(
                        db,
                        stock=stock,
                        rule_type=rule_type,
                        trigger_price=stock.current_price,
                        reference_price=None,
                        change_pct=None,
                        message=msg,
                        now_utc=ref_now,
                    )
                    health_alerts_created += 1
                    if sent_ok:
                        health_alerts_sent += 1
            continue

        raw_price = fetched_prices.get(ys)
        if raw_price is None or raw_price <= Decimal("0.00"):
            errors[stock.symbol] = f"Rejected invalid price ({raw_price})."
            if market_open:
                _increment_fail_count(db, stock.id)
            continue

        new_price = _q(raw_price)
        if stock.current_price is not None and stock.current_price > Decimal("0.00"):
            jump_pct = abs(new_price - stock.current_price) / stock.current_price * Decimal("100")
            if jump_pct > MAX_SINGLE_JUMP_PCT:
                pending_key = f"pending_price:{stock.id}"
                pending_raw = _get_setting(db, pending_key)
                confirmed = False
                if pending_raw is not None:
                    pending_val = _q(Decimal(pending_raw))
                    diff_vs_pending = (
                        abs(new_price - pending_val) / pending_val * Decimal("100")
                        if pending_val > Decimal("0")
                        else Decimal("100")
                    )
                    if diff_vs_pending <= CONFIRM_TOLERANCE_PCT:
                        confirmed = True

                if not confirmed:
                    _set_setting(db, pending_key, f"{new_price:.2f}")
                    skipped[stock.symbol] = (
                        f"Jump of {jump_pct:.2f}% (>30%) from Rs {stock.current_price:.2f} "
                        f"to Rs {new_price:.2f} requires a second confirming fetch."
                    )
                    continue

        _save_valid_price(db, stock, new_price, qty_held, ref_now)
        updated_symbols.append(stock.symbol)

    db.commit()
    return updated_symbols, skipped, errors, health_alerts_created, health_alerts_sent
