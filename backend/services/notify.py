"""Telegram notification sender and alerts_log persistence (alert only)."""

import datetime
from decimal import Decimal
import os

from dotenv import load_dotenv
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import AlertLog, Stock
from backend.schemas import TWO_PLACES
from backend.time_utils import format_ist, ist_date_of, utc_now_naive

PLACEHOLDER_TOKENS = {
    "",
    "your_telegram_bot_token_here",
    "your_telegram_chat_id_here",
}


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES)


def get_telegram_credentials() -> tuple[str | None, str | None]:
    """Read Telegram bot token and chat ID from environment/.env, ignoring placeholders."""
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    valid_token = token if token not in PLACEHOLDER_TOKENS else None
    valid_chat = chat_id if chat_id not in PLACEHOLDER_TOKENS else None
    return valid_token, valid_chat


def send_telegram_message(message: str, *, timeout: float = 10.0) -> tuple[bool, str]:
    """Send a message via the Telegram Bot API without raising exceptions."""
    token, chat_id = get_telegram_credentials()
    if not token or not chat_id:
        return False, "Telegram credentials not configured; skipped sending."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        response = requests.post(
            url,
            json={"chat_id": chat_id, "text": message},
            timeout=timeout,
        )
        if response.status_code != 200:
            return False, f"Telegram API HTTP {response.status_code}: {response.text[:200]}"
        payload = response.json()
        if not isinstance(payload, dict) or not payload.get("ok"):
            return False, f"Telegram API returned error: {payload}"
    except Exception as exc:
        return False, f"Telegram request failed: {exc}"

    return True, "Telegram message sent."


def build_rule_alert_message(
    *,
    stock_name: str,
    symbol: str,
    rule_type: str,
    current_price: Decimal,
    reference_price: Decimal,
    change_pct: Decimal,
    unrealized_pl_rs: Decimal,
    now_utc: datetime.datetime,
) -> str:
    """Format a rule alert message with IST timestamp and alert-only disclaimer."""
    ist_str = format_ist(now_utc)
    return (
        f"[{rule_type.upper()}] {stock_name} ({symbol})\n"
        f"Current Price: Rs {_q(current_price):.2f}\n"
        f"Reference Price: Rs {_q(reference_price):.2f}\n"
        f"Change: {change_pct:+.2f}%\n"
        f"Current P/L: Rs {_q(unrealized_pl_rs):+.2f}\n"
        f"Time: {ist_str}\n"
        f"Alert only. No order was placed."
    )


def build_health_alert_message(
    *,
    stock_name: str,
    symbol: str,
    rule_type: str,
    detail: str,
    now_utc: datetime.datetime,
) -> str:
    """Format a price_stale or fetch_error alert message."""
    ist_str = format_ist(now_utc)
    return (
        f"[{rule_type.upper()}] {stock_name} ({symbol})\n"
        f"Issue: {detail}\n"
        f"Time: {ist_str}\n"
        f"Alert only. No order was placed."
    )


def dispatch_and_log_alert(
    db: Session,
    *,
    stock: Stock,
    rule_type: str,
    trigger_price: Decimal | None,
    reference_price: Decimal | None,
    change_pct: Decimal | None,
    message: str,
    now_utc: datetime.datetime | None = None,
) -> tuple[AlertLog, bool, bool]:
    """Attempt Telegram delivery, log to alerts_log, and report (log, sent_ok, configured)."""
    ref_now = now_utc or utc_now_naive()
    token, chat_id = get_telegram_credentials()
    is_configured = bool(token and chat_id)

    sent_ok, _detail = send_telegram_message(message)
    log_row = AlertLog(
        stock_id=stock.id,
        rule_type=rule_type,
        trigger_price=_q(trigger_price) if trigger_price is not None else None,
        reference_price=_q(reference_price) if reference_price is not None else None,
        change_pct=_q(change_pct) if change_pct is not None else None,
        message=message,
        sent_ok=sent_ok,
        created_at=ref_now,
    )
    db.add(log_row)
    db.flush()
    return log_row, sent_ok, is_configured


def has_operational_alert_today(
    db: Session,
    stock_id: int,
    *,
    now_utc: datetime.datetime,
) -> bool:
    """Return True if price_stale or fetch_error was already logged today (IST) for stock."""
    target_ist_date = ist_date_of(now_utc)
    rows = db.execute(
        select(AlertLog.created_at).where(
            AlertLog.stock_id == stock_id,
            AlertLog.rule_type.in_(["price_stale", "fetch_error"]),
        )
    ).scalars().all()
    return any(ist_date_of(created_at) == target_ist_date for created_at in rows)


def send_test_alert() -> tuple[bool, str, str]:
    """Send a test Telegram alert and return (sent_ok, detail, message)."""
    now_utc = utc_now_naive()
    msg = (
        f"[TEST ALERT] Wealth_Tracking_System monitoring check\n"
        f"Time: {format_ist(now_utc)}\n"
        f"Alert only. No order was placed."
    )
    sent_ok, detail = send_telegram_message(msg)
    return sent_ok, detail, msg
