"""Pure rule evaluation engine for stop-loss, trailing stop, and profit targets."""

from dataclasses import dataclass
import datetime
from decimal import Decimal, ROUND_HALF_UP

from backend.schemas import TWO_PLACES
from backend.time_utils import is_price_stale, utc_now_naive

DEFAULT_STOP_LOSS_BY_RISK: dict[str, Decimal] = {
    "safe": Decimal("5.00"),
    "moderate": Decimal("8.00"),
    "high": Decimal("15.00"),
}

NEAR_THRESHOLD_PCT = Decimal("2.00")


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RuleEvaluationResult:
    """Pure output of evaluating a stock's stop-loss/trailing/profit-target rule."""

    triggered: bool
    rule_type: str | None
    current_price: Decimal | None
    reference_price: Decimal | None
    trigger_level: Decimal | None
    change_pct: Decimal | None
    updated_highest_price: Decimal | None
    stop_loss_price: Decimal | None
    distance_to_stop_pct: Decimal | None
    status: str
    reason: str


def default_stop_loss_for_risk(risk_tier: str) -> Decimal:
    """Return default stop-loss percentage for a risk tier."""
    return DEFAULT_STOP_LOSS_BY_RISK.get(risk_tier, Decimal("8.00"))


def evaluate_stop_loss_rule(
    *,
    quantity_held: int,
    avg_buy_price: Decimal,
    current_price: Decimal | None,
    highest_price_since_buy: Decimal | None,
    stop_loss_pct: Decimal,
    trailing_pct: Decimal | None = None,
    profit_target_pct: Decimal | None = None,
    is_active: bool = True,
    cooldown_hours: int = 24,
    last_alerted_at: datetime.datetime | None = None,
    price_updated_at: datetime.datetime | None = None,
    now_utc: datetime.datetime | None = None,
    is_stale: bool | None = None,
) -> RuleEvaluationResult:
    """Evaluate fixed stop-loss, trailing stop, and profit target as a pure function."""
    ref_now = now_utc or utc_now_naive()
    avg_cost = Decimal(avg_buy_price)
    cur_p = _q(current_price) if current_price is not None else None

    if quantity_held <= 0:
        return RuleEvaluationResult(
            triggered=False,
            rule_type=None,
            current_price=cur_p,
            reference_price=None,
            trigger_level=None,
            change_pct=None,
            updated_highest_price=None,
            stop_loss_price=None,
            distance_to_stop_pct=None,
            status="NO_HOLDING",
            reason="Quantity held is 0.",
        )

    if cur_p is not None and cur_p > Decimal("0.00"):
        if highest_price_since_buy is not None:
            updated_highest = max(_q(highest_price_since_buy), cur_p)
        else:
            updated_highest = cur_p
    else:
        updated_highest = (
            _q(highest_price_since_buy) if highest_price_since_buy is not None else None
        )

    fixed_exact = avg_cost * (Decimal("1") - Decimal(stop_loss_pct) / Decimal("100"))
    fixed_stop_q = _q(fixed_exact)

    trailing_exact: Decimal | None = None
    trailing_stop_q: Decimal | None = None
    if trailing_pct is not None and trailing_pct > Decimal("0") and updated_highest is not None:
        trailing_exact = updated_highest * (Decimal("1") - Decimal(trailing_pct) / Decimal("100"))
        trailing_stop_q = _q(trailing_exact)

    effective_stop_q = (
        max(fixed_stop_q, trailing_stop_q) if trailing_stop_q is not None else fixed_stop_q
    )

    if not is_active:
        return RuleEvaluationResult(
            triggered=False,
            rule_type=None,
            current_price=cur_p,
            reference_price=None,
            trigger_level=effective_stop_q,
            change_pct=None,
            updated_highest_price=updated_highest,
            stop_loss_price=effective_stop_q,
            distance_to_stop_pct=None,
            status="INACTIVE",
            reason="Rule is inactive.",
        )

    if cur_p is None or cur_p <= Decimal("0.00"):
        return RuleEvaluationResult(
            triggered=False,
            rule_type=None,
            current_price=cur_p,
            reference_price=None,
            trigger_level=effective_stop_q,
            change_pct=None,
            updated_highest_price=updated_highest,
            stop_loss_price=effective_stop_q,
            distance_to_stop_pct=None,
            status="NO_PRICE",
            reason="Current price is missing.",
        )

    distance_to_stop_pct = _q(((cur_p - effective_stop_q) / cur_p) * Decimal("100"))

    stale = is_price_stale(price_updated_at, ref_now) if is_stale is None else is_stale

    profit_exact: Decimal | None = None
    if profit_target_pct is not None and profit_target_pct > Decimal("0"):
        profit_exact = avg_cost * (Decimal("1") + Decimal(profit_target_pct) / Decimal("100"))

    matched_rule: str | None = None
    reference_price: Decimal | None = None
    trigger_level: Decimal | None = effective_stop_q

    trailing_breached = trailing_exact is not None and cur_p <= trailing_exact
    fixed_breached = cur_p <= fixed_exact
    profit_breached = profit_exact is not None and cur_p >= profit_exact

    if trailing_breached and (
        not fixed_breached
        or (trailing_exact is not None and trailing_exact > fixed_exact)
    ):
        matched_rule = "trailing"
        reference_price = updated_highest
        trigger_level = trailing_stop_q
    elif fixed_breached:
        matched_rule = "stop_loss"
        reference_price = _q(avg_cost)
        trigger_level = fixed_stop_q
    elif profit_breached:
        matched_rule = "profit_target"
        reference_price = _q(avg_cost)
        assert profit_exact is not None
        trigger_level = _q(profit_exact)

    change_pct: Decimal | None = None
    if reference_price is not None and reference_price > Decimal("0.00"):
        change_pct = _q(((cur_p - reference_price) / reference_price) * Decimal("100"))

    if matched_rule is not None:
        status = "TRIGGERED"
    elif distance_to_stop_pct <= NEAR_THRESHOLD_PCT:
        status = "NEAR"
    else:
        status = "OK"

    if stale:
        return RuleEvaluationResult(
            triggered=False,
            rule_type=matched_rule,
            current_price=cur_p,
            reference_price=reference_price,
            trigger_level=trigger_level,
            change_pct=change_pct,
            updated_highest_price=updated_highest,
            stop_loss_price=effective_stop_q,
            distance_to_stop_pct=distance_to_stop_pct,
            status=status,
            reason="Price is stale.",
        )

    if matched_rule is None:
        return RuleEvaluationResult(
            triggered=False,
            rule_type=None,
            current_price=cur_p,
            reference_price=_q(avg_cost),
            trigger_level=effective_stop_q,
            change_pct=_q(((cur_p - avg_cost) / avg_cost) * Decimal("100"))
            if avg_cost > Decimal("0")
            else None,
            updated_highest_price=updated_highest,
            stop_loss_price=effective_stop_q,
            distance_to_stop_pct=distance_to_stop_pct,
            status=status,
            reason="No rule condition triggered.",
        )

    if last_alerted_at is not None and cooldown_hours > 0:
        elapsed = ref_now - last_alerted_at
        if elapsed < datetime.timedelta(hours=cooldown_hours):
            return RuleEvaluationResult(
                triggered=False,
                rule_type=matched_rule,
                current_price=cur_p,
                reference_price=reference_price,
                trigger_level=trigger_level,
                change_pct=change_pct,
                updated_highest_price=updated_highest,
                stop_loss_price=effective_stop_q,
                distance_to_stop_pct=distance_to_stop_pct,
                status=status,
                reason="Within alert cooldown window.",
            )

    return RuleEvaluationResult(
        triggered=True,
        rule_type=matched_rule,
        current_price=cur_p,
        reference_price=reference_price,
        trigger_level=trigger_level,
        change_pct=change_pct,
        updated_highest_price=updated_highest,
        stop_loss_price=effective_stop_q,
        distance_to_stop_pct=distance_to_stop_pct,
        status=status,
        reason=f"{matched_rule} triggered.",
    )
