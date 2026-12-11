"""Pure portfolio rebalancing suggestion engine (suggestions only; never places orders)."""

from dataclasses import dataclass
import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Stock, StockTrade
from backend.portfolio_services import _compute_broker_cash, _replay_stock_trades, get_settings
from backend.schemas import (
    TWO_PLACES,
    PriceFreshness,
    RebalanceItemRead,
    RebalanceResponse,
)
from backend.time_utils import is_price_stale, utc_now_naive

REBALANCE_DISCLAIMER = (
    "Suggestions only. No orders are placed. Place orders yourself in your broker app."
)
TAX_NOTE_LINE = "Tax impact not calculated. Check holding period and rules."


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RebalanceStockInput:
    """Pure input snapshot for one active stock in rebalancing calculations."""

    stock_id: int
    symbol: str
    name: str
    risk_tier: str
    target_pct: Decimal
    current_price: Decimal | None
    price_updated_at: datetime.datetime | None
    quantity_held: int
    avg_buy_price: Decimal
    is_stale: bool | None = None


@dataclass
class _DraftRow:
    stock: RebalanceStockInput
    freshness: PriceFreshness
    current_value: Decimal
    target_value: Decimal
    current_pct: Decimal
    target_pct: Decimal
    drift_pct: Decimal
    action: str
    shares: int
    estimated_amount: Decimal
    estimated_charges: Decimal
    reason: str
    estimated_realized_pl: Decimal | None = None
    tax_note: str | None = None
    underweight_rs: Decimal = Decimal("0.00")


def calculate_rebalance(
    stocks: list[RebalanceStockInput],
    *,
    portfolio_budget: Decimal,
    broker_cash: Decimal,
    drift_threshold: Decimal,
    min_trade_value: Decimal,
    estimated_charges_pct: Decimal,
    now_utc: datetime.datetime | None = None,
) -> RebalanceResponse:
    """Purely compute SELL-first, cash-constrained BUY/SELL/HOLD rebalancing suggestions."""
    ref_now = now_utc or utc_now_naive()
    cash_available_initial = max(_q(broker_cash), Decimal("0.00"))
    charges_pct = max(_q(estimated_charges_pct), Decimal("0.00"))
    min_trade = max(_q(min_trade_value), Decimal("0.00"))
    threshold = max(_q(drift_threshold), Decimal("0.00"))

    total_target_pct = _q(sum((_q(s.target_pct) for s in stocks), Decimal("0.00")))
    target_warning = (
        f"Active stock target percentages sum to {total_target_pct:.2f}% (expected 100.00%)."
        if total_target_pct != Decimal("100.00")
        else None
    )

    valuations: list[Decimal] = []
    freshness_list: list[PriceFreshness] = []
    for s in stocks:
        has_price = s.current_price is not None and _q(s.current_price) > Decimal("0.00")
        if not has_price:
            freshness: PriceFreshness = "MISSING"
            cur_val = _q(Decimal(s.quantity_held) * _q(s.avg_buy_price))
        else:
            stale = (
                s.is_stale
                if s.is_stale is not None
                else is_price_stale(s.price_updated_at, ref_now)
            )
            freshness = "STALE" if stale else "FRESH"
            cur_val = _q(Decimal(s.quantity_held) * _q(s.current_price))  # type: ignore[arg-type]
        valuations.append(cur_val)
        freshness_list.append(freshness)

    holdings_value = _q(sum(valuations, Decimal("0.00")))
    total_portfolio_value = _q(holdings_value + cash_available_initial)

    drafts: list[_DraftRow] = []
    total_net_sell_proceeds = Decimal("0.00")

    for s, cur_val, freshness in zip(stocks, valuations, freshness_list):
        target_pct = _q(s.target_pct)
        target_value = _q(total_portfolio_value * target_pct / Decimal("100"))
        current_pct = (
            _q((cur_val / total_portfolio_value) * Decimal("100"))
            if total_portfolio_value > Decimal("0.00")
            else Decimal("0.00")
        )
        drift_pct = _q(current_pct - target_pct)
        difference = _q(target_value - cur_val)

        if freshness == "MISSING":
            drafts.append(
                _DraftRow(
                    stock=s,
                    freshness=freshness,
                    current_value=cur_val,
                    target_value=target_value,
                    current_pct=current_pct,
                    target_pct=target_pct,
                    drift_pct=drift_pct,
                    action="HOLD",
                    shares=0,
                    estimated_amount=Decimal("0.00"),
                    estimated_charges=Decimal("0.00"),
                    reason="Skipped: current price is missing.",
                )
            )
            continue

        if freshness == "STALE":
            drafts.append(
                _DraftRow(
                    stock=s,
                    freshness=freshness,
                    current_value=cur_val,
                    target_value=target_value,
                    current_pct=current_pct,
                    target_pct=target_pct,
                    drift_pct=drift_pct,
                    action="HOLD",
                    shares=0,
                    estimated_amount=Decimal("0.00"),
                    estimated_charges=Decimal("0.00"),
                    reason="Skipped: current price is stale (> 30 min old during market hours).",
                )
            )
            continue

        assert s.current_price is not None
        price = _q(s.current_price)

        if abs(drift_pct) < threshold:
            drafts.append(
                _DraftRow(
                    stock=s,
                    freshness=freshness,
                    current_value=cur_val,
                    target_value=target_value,
                    current_pct=current_pct,
                    target_pct=target_pct,
                    drift_pct=drift_pct,
                    action="HOLD",
                    shares=0,
                    estimated_amount=Decimal("0.00"),
                    estimated_charges=Decimal("0.00"),
                    reason=(
                        f"Skipped: drift ({drift_pct:+.2f}%) is under the "
                        f"{threshold:.2f}% drift threshold."
                    ),
                )
            )
            continue

        # Process SELL candidates first (overweight -> difference < 0)
        if difference < Decimal("0.00"):
            sell_shares = min(s.quantity_held, int((-difference) // price))
            if s.quantity_held <= 0 or sell_shares <= 0:
                drafts.append(
                    _DraftRow(
                        stock=s,
                        freshness=freshness,
                        current_value=cur_val,
                        target_value=target_value,
                        current_pct=current_pct,
                        target_pct=target_pct,
                        drift_pct=drift_pct,
                        action="HOLD",
                        shares=0,
                        estimated_amount=Decimal("0.00"),
                        estimated_charges=Decimal("0.00"),
                        reason=(
                            "Skipped: no whole shares available to sell."
                            if s.quantity_held <= 0
                            else f"Skipped: overweight Rs {-difference:.2f} is below 1 share price (Rs {price:.2f})."
                        ),
                    )
                )
                continue

            est_amount = _q(Decimal(sell_shares) * price)
            if est_amount < min_trade:
                drafts.append(
                    _DraftRow(
                        stock=s,
                        freshness=freshness,
                        current_value=cur_val,
                        target_value=target_value,
                        current_pct=current_pct,
                        target_pct=target_pct,
                        drift_pct=drift_pct,
                        action="HOLD",
                        shares=0,
                        estimated_amount=Decimal("0.00"),
                        estimated_charges=Decimal("0.00"),
                        reason=(
                            f"Skipped: SELL value Rs {est_amount:.2f} is below minimum "
                            f"trade value Rs {min_trade:.2f}."
                        ),
                    )
                )
                continue

            sell_charges = _q(est_amount * charges_pct / Decimal("100"))
            net_proceeds = max(_q(est_amount - sell_charges), Decimal("0.00"))
            total_net_sell_proceeds += net_proceeds

            avg_cost = _q(s.avg_buy_price)
            realized_pl = _q((price - avg_cost) * Decimal(sell_shares) - sell_charges)
            pl_label = "gain" if realized_pl >= Decimal("0.00") else "loss"
            tax_note = (
                f"Estimated realized {pl_label}: Rs {realized_pl:+.2f} "
                f"(avg cost Rs {avg_cost:.2f}). {TAX_NOTE_LINE}"
            )

            drafts.append(
                _DraftRow(
                    stock=s,
                    freshness=freshness,
                    current_value=cur_val,
                    target_value=target_value,
                    current_pct=current_pct,
                    target_pct=target_pct,
                    drift_pct=drift_pct,
                    action="SELL",
                    shares=sell_shares,
                    estimated_amount=est_amount,
                    estimated_charges=sell_charges,
                    reason=(
                        f"Overweight by {drift_pct:+.2f}%; sell {sell_shares} share(s) "
                        f"for ~Rs {net_proceeds:.2f} net proceeds."
                    ),
                    estimated_realized_pl=realized_pl,
                    tax_note=tax_note,
                )
            )
            continue

        # Process BUY candidates (underweight -> difference > 0)
        if difference > Decimal("0.00"):
            buy_shares = int(difference // price)
            if buy_shares <= 0:
                drafts.append(
                    _DraftRow(
                        stock=s,
                        freshness=freshness,
                        current_value=cur_val,
                        target_value=target_value,
                        current_pct=current_pct,
                        target_pct=target_pct,
                        drift_pct=drift_pct,
                        action="HOLD",
                        shares=0,
                        estimated_amount=Decimal("0.00"),
                        estimated_charges=Decimal("0.00"),
                        reason=(
                            f"Skipped: underweight Rs {difference:.2f} is below 1 whole "
                            f"share price (Rs {price:.2f})."
                        ),
                    )
                )
                continue

            est_amount = _q(Decimal(buy_shares) * price)
            if est_amount < min_trade:
                drafts.append(
                    _DraftRow(
                        stock=s,
                        freshness=freshness,
                        current_value=cur_val,
                        target_value=target_value,
                        current_pct=current_pct,
                        target_pct=target_pct,
                        drift_pct=drift_pct,
                        action="HOLD",
                        shares=0,
                        estimated_amount=Decimal("0.00"),
                        estimated_charges=Decimal("0.00"),
                        reason=(
                            f"Skipped: BUY value Rs {est_amount:.2f} is below minimum "
                            f"trade value Rs {min_trade:.2f}."
                        ),
                    )
                )
                continue

            buy_charges = _q(est_amount * charges_pct / Decimal("100"))
            drafts.append(
                _DraftRow(
                    stock=s,
                    freshness=freshness,
                    current_value=cur_val,
                    target_value=target_value,
                    current_pct=current_pct,
                    target_pct=target_pct,
                    drift_pct=drift_pct,
                    action="BUY",
                    shares=buy_shares,
                    estimated_amount=est_amount,
                    estimated_charges=buy_charges,
                    reason=(
                        f"Underweight by {drift_pct:.2f}%; buy {buy_shares} share(s) "
                        f"to move toward Rs {target_value:.2f} target."
                    ),
                    underweight_rs=difference,
                )
            )
            continue

        drafts.append(
            _DraftRow(
                stock=s,
                freshness=freshness,
                current_value=cur_val,
                target_value=target_value,
                current_pct=current_pct,
                target_pct=target_pct,
                drift_pct=drift_pct,
                action="HOLD",
                shares=0,
                estimated_amount=Decimal("0.00"),
                estimated_charges=Decimal("0.00"),
                reason="On target; no trade needed.",
            )
        )

    # Cap total buys against broker cash + net sell proceeds, reducing in order of largest underweight
    available_after_sells = _q(cash_available_initial + _q(total_net_sell_proceeds))
    buy_rows = [d for d in drafts if d.action == "BUY"]
    total_buy_cost = _q(sum((d.estimated_amount for d in buy_rows), Decimal("0.00")))

    if total_buy_cost > available_after_sells:
        ordered_buys = sorted(
            buy_rows,
            key=lambda d: (-d.underweight_rs, d.stock.stock_id),
        )
        for row in ordered_buys:
            if total_buy_cost <= available_after_sells:
                break
            assert row.stock.current_price is not None
            price = _q(row.stock.current_price)
            orig_shares = row.shares
            excess = _q(total_buy_cost - available_after_sells)
            max_cut = int((excess / price).to_integral_value(rounding=ROUND_CEILING))
            shares_to_cut = min(orig_shares, max(1, max_cut))
            new_shares = orig_shares - shares_to_cut
            new_amount = _q(Decimal(new_shares) * price)

            if new_shares <= 0 or new_amount < min_trade:
                row.action = "HOLD"
                row.shares = 0
                row.estimated_amount = Decimal("0.00")
                row.estimated_charges = Decimal("0.00")
                row.reason = (
                    f"Skipped: insufficient available cash (Rs {available_after_sells:.2f}) "
                    f"for minimum trade value Rs {min_trade:.2f}."
                )
            else:
                row.shares = new_shares
                row.estimated_amount = new_amount
                row.estimated_charges = _q(new_amount * charges_pct / Decimal("100"))
                row.reason = (
                    f"Underweight by {row.drift_pct:.2f}%; reduced BUY from {orig_shares} to "
                    f"{new_shares} share(s) due to cash limit (Rs {available_after_sells:.2f} available)."
                )

            total_buy_cost = _q(
                sum((d.estimated_amount for d in drafts if d.action == "BUY"), Decimal("0.00"))
            )

    estimated_leftover_cash = _q(available_after_sells - total_buy_cost)

    items = [
        RebalanceItemRead(
            stock_id=d.stock.stock_id,
            symbol=d.stock.symbol,
            name=d.stock.name,
            risk_tier=d.stock.risk_tier,  # type: ignore[arg-type]
            quantity_held=d.stock.quantity_held,
            avg_buy_price=_q(d.stock.avg_buy_price),
            current_price=_q(d.stock.current_price) if d.stock.current_price is not None else None,
            price_freshness=d.freshness,
            current_value=d.current_value,
            target_value=d.target_value,
            current_pct=d.current_pct,
            target_pct=d.target_pct,
            drift_pct=d.drift_pct,
            action=d.action,  # type: ignore[arg-type]
            shares=d.shares,
            estimated_amount=d.estimated_amount,
            estimated_charges=d.estimated_charges,
            reason=d.reason,
            estimated_realized_pl=d.estimated_realized_pl,
            tax_note=d.tax_note,
        )
        for d in drafts
    ]

    return RebalanceResponse(
        portfolio_budget=_q(portfolio_budget),
        drift_threshold=threshold,
        min_trade_value=min_trade,
        estimated_charges_pct=charges_pct,
        total_target_pct=total_target_pct,
        target_pct_warning=target_warning,
        broker_cash=cash_available_initial,
        holdings_value=holdings_value,
        total_portfolio_value=total_portfolio_value,
        estimated_sell_proceeds_net=_q(total_net_sell_proceeds),
        estimated_buy_cost=total_buy_cost,
        estimated_leftover_cash=estimated_leftover_cash,
        disclaimer=REBALANCE_DISCLAIMER,
        items=items,
    )


def get_rebalance_suggestions(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> RebalanceResponse:
    """Load active stocks, holdings, broker cash, and settings to compute rebalance suggestions."""
    ref_now = now_utc or utc_now_naive()
    settings = get_settings(db)
    broker_cash = _compute_broker_cash(db, lock_rows=False)

    active_stocks = (
        db.execute(select(Stock).where(Stock.is_active.is_(True)).order_by(Stock.id.asc()))
        .scalars()
        .all()
    )
    stock_ids = [s.id for s in active_stocks]
    trades_by_stock: dict[int, list[tuple[datetime.date, int, str, int, Decimal, Decimal]]] = {}
    if stock_ids:
        trades = db.execute(
            select(
                StockTrade.stock_id,
                StockTrade.trade_date,
                StockTrade.id,
                StockTrade.side,
                StockTrade.quantity,
                StockTrade.price,
                StockTrade.charges,
            )
            .where(StockTrade.stock_id.in_(stock_ids))
            .order_by(StockTrade.trade_date.asc(), StockTrade.id.asc())
        ).all()
        for stock_id, t_date, t_id, side, qty, price, charges in trades:
            trades_by_stock.setdefault(stock_id, []).append(
                (t_date, t_id, side, qty, price, charges)
            )

    inputs: list[RebalanceStockInput] = []
    for stock in active_stocks:
        qty_held, avg_buy_price, _, _ = _replay_stock_trades(trades_by_stock.get(stock.id, []))
        inputs.append(
            RebalanceStockInput(
                stock_id=stock.id,
                symbol=stock.symbol,
                name=stock.name,
                risk_tier=stock.risk_tier,
                target_pct=_q(stock.target_pct),
                current_price=_q(stock.current_price) if stock.current_price is not None else None,
                price_updated_at=stock.price_updated_at,
                quantity_held=qty_held,
                avg_buy_price=avg_buy_price,
            )
        )

    return calculate_rebalance(
        inputs,
        portfolio_budget=settings.portfolio_budget,
        broker_cash=broker_cash,
        drift_threshold=settings.drift_threshold,
        min_trade_value=settings.min_trade_value,
        estimated_charges_pct=settings.estimated_charges_pct,
        now_utc=ref_now,
    )
