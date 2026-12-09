"""Timezone utilities: store UTC naive datetimes, display and schedule in Asia/Kolkata."""

import datetime
from zoneinfo import ZoneInfo

UTC = datetime.timezone.utc
IST = ZoneInfo("Asia/Kolkata")

MARKET_OPEN_IST = datetime.time(9, 15)
MARKET_CLOSE_IST = datetime.time(15, 30)
STALE_MINUTES = 30


def utc_now_naive() -> datetime.datetime:
    """Return current UTC time as a naive datetime for MySQL DATETIME columns."""
    return datetime.datetime.now(UTC).replace(tzinfo=None)


def to_ist(dt: datetime.datetime) -> datetime.datetime:
    """Convert a naive-UTC or timezone-aware datetime to Asia/Kolkata."""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.astimezone(IST)


def format_ist(dt: datetime.datetime | None) -> str | None:
    """Format a UTC datetime in IST for display and Telegram messages."""
    if dt is None:
        return None
    return to_ist(dt).strftime("%Y-%m-%d %H:%M:%S IST")


def ist_date_of(dt: datetime.datetime) -> datetime.date:
    """Return the calendar date in Asia/Kolkata for a UTC datetime."""
    return to_ist(dt).date()


def is_market_hours(now_utc: datetime.datetime | None = None) -> bool:
    """Return True if now_utc falls within Mon-Fri 09:15-15:30 Asia/Kolkata."""
    ref = now_utc or utc_now_naive()
    ist_dt = to_ist(ref)
    if ist_dt.weekday() >= 5:
        return False
    return MARKET_OPEN_IST <= ist_dt.time() <= MARKET_CLOSE_IST


def is_price_stale(
    price_updated_at: datetime.datetime | None,
    now_utc: datetime.datetime | None = None,
    *,
    stale_minutes: int = STALE_MINUTES,
) -> bool:
    """Return True if price is missing or older than 30 minutes during market hours."""
    if price_updated_at is None:
        return True
    ref = now_utc or utc_now_naive()
    if not is_market_hours(ref):
        return False
    ref_naive = ref.replace(tzinfo=None) if ref.tzinfo is not None else ref
    updated_naive = (
        price_updated_at.replace(tzinfo=None)
        if price_updated_at.tzinfo is not None
        else price_updated_at
    )
    return (ref_naive - updated_naive) > datetime.timedelta(minutes=stale_minutes)
