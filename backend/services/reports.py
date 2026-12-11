"""Net worth history snapshots, unified monthly reports, and CSV/XLSX exports."""

import csv
import datetime
from decimal import Decimal, ROUND_HALF_UP
import io

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import NetWorthSnapshot, Stock, StockTrade
from backend.portfolio_services import _replay_stock_trades, get_portfolio
from backend.schemas import (
    TWO_PLACES,
    CategoryIncomeTotal,
    MonthComparisonMetric,
    MonthlyReportComparison,
    MonthlyReportRead,
    NetWorthMonthSpan,
    NetWorthSnapshotRead,
    PortfolioMonthlySummary,
    TopExpenseItem,
)
from backend.services import budgets as budget_services
from backend.services import goals as goal_services
from backend.services import ledger
from backend.time_utils import format_ist, ist_date_of, utc_now_naive


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _money_str(value: Decimal | None) -> str:
    if value is None:
        return ""
    return f"{_q(value):.2f}"


def _to_snapshot_read(row: NetWorthSnapshot) -> NetWorthSnapshotRead:
    return NetWorthSnapshotRead(
        id=row.id,
        snapshot_date=row.snapshot_date,
        bank_total=_q(row.bank_total),
        cash_total=_q(row.cash_total),
        broker_cash=_q(row.broker_cash),
        holdings_value=_q(row.holdings_value),
        total=_q(row.total),
        created_at=row.created_at,
        created_at_ist=format_ist(row.created_at) or "",
    )


def capture_daily_net_worth_snapshot(
    db: Session,
    *,
    now_utc: datetime.datetime | None = None,
) -> NetWorthSnapshotRead:
    """Save or idempotently update today's net worth snapshot using shared summary logic."""
    ref_now = now_utc or utc_now_naive()
    snap_date = ist_date_of(ref_now)

    summary = ledger.get_summary(db)
    bank_total = _q(
        sum(
            (acc.current_balance for acc in summary.accounts if acc.type == "bank"),
            Decimal("0.00"),
        )
    )
    cash_total = _q(
        sum(
            (acc.current_balance for acc in summary.accounts if acc.type == "cash"),
            Decimal("0.00"),
        )
    )
    broker_cash = _q(summary.broker_cash)
    holdings_value = _q(summary.holdings_value)
    total = _q(summary.total_net_worth)

    existing = db.execute(
        select(NetWorthSnapshot).where(NetWorthSnapshot.snapshot_date == snap_date)
    ).scalar_one_or_none()

    if existing is None:
        snap = NetWorthSnapshot(
            snapshot_date=snap_date,
            bank_total=bank_total,
            cash_total=cash_total,
            broker_cash=broker_cash,
            holdings_value=holdings_value,
            total=total,
            created_at=ref_now,
        )
        db.add(snap)
        db.commit()
        db.refresh(snap)
        return _to_snapshot_read(snap)

    existing.bank_total = bank_total
    existing.cash_total = cash_total
    existing.broker_cash = broker_cash
    existing.holdings_value = holdings_value
    existing.total = total
    existing.created_at = ref_now
    db.commit()
    db.refresh(existing)
    return _to_snapshot_read(existing)


def list_net_worth_snapshots(
    db: Session,
    *,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> list[NetWorthSnapshotRead]:
    """List saved net worth snapshots chronologically with optional date filters."""
    if start_date and end_date and start_date > end_date:
        raise ledger.ValidationError("start_date cannot be after end_date.")

    stmt = select(NetWorthSnapshot).order_by(NetWorthSnapshot.snapshot_date.asc())
    if start_date is not None:
        stmt = stmt.where(NetWorthSnapshot.snapshot_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(NetWorthSnapshot.snapshot_date <= end_date)

    rows = db.execute(stmt).scalars().all()
    return [_to_snapshot_read(row) for row in rows]


def _build_comparison_metric(current: Decimal, previous: Decimal) -> MonthComparisonMetric:
    cur_q = _q(current)
    prev_q = _q(previous)
    diff = _q(cur_q - prev_q)
    pct: Decimal | None = None
    if prev_q != Decimal("0.00"):
        pct = _q((diff / abs(prev_q)) * Decimal("100"))
    return MonthComparisonMetric(
        current=cur_q,
        previous=prev_q,
        change_rs=diff,
        change_pct=pct,
    )


def _compute_portfolio_monthly_summary(
    db: Session,
    *,
    start_dt: datetime.date,
    end_dt: datetime.date,
    now_utc: datetime.datetime,
) -> PortfolioMonthlySummary:
    portfolio = get_portfolio(db, now_utc=now_utc)
    stocks = db.execute(select(Stock).order_by(Stock.id.asc())).scalars().all()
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

    trades_by_stock: dict[int, list[tuple[datetime.date, int, str, int, Decimal, Decimal]]] = {}
    buys_in_month = Decimal("0.00")
    sells_in_month = Decimal("0.00")

    for stock_id, t_date, t_id, side, qty, price, charges in all_trades:
        trades_by_stock.setdefault(stock_id, []).append(
            (t_date, t_id, side, qty, price, charges)
        )
        if start_dt <= t_date <= end_dt:
            gross = _q(Decimal(qty) * _q(price))
            fee = _q(charges)
            if side == "buy":
                buys_in_month += _q(gross + fee)
            elif side == "sell":
                sells_in_month += _q(gross - fee)

    realized_in_month = Decimal("0.00")
    for stock in stocks:
        s_trades = trades_by_stock.get(stock.id, [])
        if not s_trades:
            continue
        _, _, _, realized_before = _replay_stock_trades([t for t in s_trades if t[0] < start_dt])
        _, _, _, realized_through_end = _replay_stock_trades(
            [t for t in s_trades if t[0] <= end_dt]
        )
        realized_in_month += _q(realized_through_end - realized_before)

    return PortfolioMonthlySummary(
        current_invested=_q(portfolio.total_invested),
        current_holdings_value=_q(portfolio.total_current_value),
        unrealized_pl=_q(portfolio.total_unrealized_pl),
        unrealized_pl_pct=_q(portfolio.total_unrealized_pl_pct),
        realized_pl_in_month=_q(realized_in_month),
        realized_pl_total=_q(portfolio.total_realized_pl),
        buys_in_month=_q(buys_in_month),
        sells_in_month=_q(sells_in_month),
    )


def get_monthly_report(
    db: Session,
    *,
    month: str | None = None,
    now_utc: datetime.datetime | None = None,
) -> MonthlyReportRead:
    """Build a complete monthly report using the shared ledger, budget, goal, and portfolio logic."""
    ref_now = now_utc or utc_now_naive()
    month_str, start_dt, end_dt = budget_services.parse_month_string(month, now_utc=ref_now)
    prev_end_date = start_dt - datetime.timedelta(days=1)
    prev_month_str, prev_start_dt, prev_end_dt = budget_services.parse_month_string(
        prev_end_date.strftime("%Y-%m"),
        now_utc=ref_now,
    )

    cur_period = ledger.get_period_report(db, start_date=start_dt, end_date=end_dt)
    prev_period = ledger.get_period_report(db, start_date=prev_start_dt, end_date=prev_end_dt)

    total_income = _q(cur_period.total_income)
    total_expense = _q(cur_period.total_expense)
    net_saving = _q(total_income - total_expense)

    if total_income > Decimal("0.00"):
        savings_rate_pct = _q((net_saving / total_income) * Decimal("100"))
        savings_rate_note = None
    else:
        savings_rate_pct = Decimal("0.00")
        savings_rate_note = "No income recorded in this month."

    month_txs = ledger.list_transactions(db, start_date=start_dt, end_date=end_dt)

    income_map: dict[tuple[int | None, str], Decimal] = {}
    expense_rows: list[TopExpenseItem] = []
    for tx in month_txs:
        if tx.type == "income":
            cat_name = tx.category_name or "Uncategorized"
            key = (tx.category_id, cat_name)
            income_map[key] = _q(income_map.get(key, Decimal("0.00")) + _q(tx.amount))
        elif tx.type == "expense":
            expense_rows.append(
                TopExpenseItem(
                    transaction_id=tx.id,
                    date=tx.date,
                    amount=_q(tx.amount),
                    category_name=tx.category_name or "Uncategorized",
                    account_name=tx.account_name,
                    note=tx.note,
                )
            )

    income_by_category = [
        CategoryIncomeTotal(category_id=cat_id, category_name=cat_name, total=_q(total))
        for (cat_id, cat_name), total in sorted(
            income_map.items(),
            key=lambda item: (-item[1], item[0][1]),
        )
    ]

    top_expenses = sorted(
        expense_rows,
        key=lambda row: (-row.amount, -row.date.toordinal(), -row.transaction_id),
    )[:5]

    comparison = MonthlyReportComparison(
        previous_month=prev_month_str,
        income=_build_comparison_metric(total_income, prev_period.total_income),
        expense=_build_comparison_metric(total_expense, prev_period.total_expense),
        net_saving=_build_comparison_metric(net_saving, prev_period.net),
    )

    budgets = budget_services.get_budgets_status(
        db,
        month=month_str,
        active_only=True,
        now_utc=ref_now,
    )
    goals = goal_services.list_goals(db, now_utc=ref_now)
    portfolio_summary = _compute_portfolio_monthly_summary(
        db,
        start_dt=start_dt,
        end_dt=end_dt,
        now_utc=ref_now,
    )

    snapshots = list_net_worth_snapshots(db, start_date=start_dt, end_date=end_dt)
    net_worth_span: NetWorthMonthSpan | None = None
    if snapshots:
        first = snapshots[0]
        last = snapshots[-1]
        nw_change = _q(last.total - first.total)
        nw_pct: Decimal | None = None
        if first.total != Decimal("0.00"):
            nw_pct = _q((nw_change / abs(first.total)) * Decimal("100"))
        net_worth_span = NetWorthMonthSpan(
            start_date=first.snapshot_date,
            start_total=_q(first.total),
            end_date=last.snapshot_date,
            end_total=_q(last.total),
            change_rs=nw_change,
            change_pct=nw_pct,
        )

    return MonthlyReportRead(
        month=month_str,
        start_date=start_dt,
        end_date=end_dt,
        total_income=total_income,
        total_expense=total_expense,
        net_saving=net_saving,
        savings_rate_pct=savings_rate_pct,
        savings_rate_note=savings_rate_note,
        expense_by_category=cur_period.expense_by_category,
        income_by_category=income_by_category,
        top_expenses=top_expenses,
        comparison=comparison,
        budgets=budgets,
        goals=goals,
        portfolio=portfolio_summary,
        net_worth=net_worth_span,
    )


def export_transactions_csv(
    db: Session,
    *,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
    account_id: int | None = None,
) -> str:
    """Export filtered ledger transactions as RFC-4180 CSV with 2-decimal money."""
    txs = ledger.list_transactions(
        db,
        start_date=start_date,
        end_date=end_date,
        account_id=account_id,
    )

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "ID",
            "Date",
            "Type",
            "Direction",
            "Account",
            "To Account",
            "Category",
            "Amount (Rs)",
            "Note",
            "Created At (IST)",
        ]
    )
    for tx in txs:
        writer.writerow(
            [
                tx.id,
                tx.date.isoformat(),
                tx.type,
                tx.direction or "",
                tx.account_name,
                tx.to_account_name or "",
                tx.category_name or "",
                _money_str(tx.amount),
                tx.note or "",
                format_ist(tx.created_at) or "",
            ]
        )

    return buf.getvalue()


def export_monthly_xlsx(
    db: Session,
    *,
    month: str | None = None,
    now_utc: datetime.datetime | None = None,
) -> tuple[str, bytes]:
    """Generate an Excel workbook (Summary, Expenses by Category, Transactions, Portfolio)."""
    ref_now = now_utc or utc_now_naive()
    report = get_monthly_report(db, month=month, now_utc=ref_now)
    month_txs = ledger.list_transactions(
        db,
        start_date=report.start_date,
        end_date=report.end_date,
    )
    portfolio = get_portfolio(db, now_utc=ref_now)

    wb = Workbook()

    # 1. Summary sheet
    ws_sum = wb.active
    assert ws_sum is not None
    ws_sum.title = "Summary"
    ws_sum.append(["Metric", "Value"])
    ws_sum.append(["Month", report.month])
    ws_sum.append(["Period Start", report.start_date.isoformat()])
    ws_sum.append(["Period End", report.end_date.isoformat()])
    ws_sum.append(["Total Income (Rs)", _money_str(report.total_income)])
    ws_sum.append(["Total Expense (Rs)", _money_str(report.total_expense)])
    ws_sum.append(["Net Saving (Rs)", _money_str(report.net_saving)])
    ws_sum.append(["Savings Rate (%)", _money_str(report.savings_rate_pct)])
    ws_sum.append(["Previous Month", report.comparison.previous_month])
    ws_sum.append(["Prev Month Income (Rs)", _money_str(report.comparison.income.previous)])
    ws_sum.append(["Prev Month Expense (Rs)", _money_str(report.comparison.expense.previous)])
    ws_sum.append(["Portfolio Invested (Rs)", _money_str(report.portfolio.current_invested)])
    ws_sum.append(["Portfolio Current Value (Rs)", _money_str(report.portfolio.current_holdings_value)])
    ws_sum.append(["Realized P/L In Month (Rs)", _money_str(report.portfolio.realized_pl_in_month)])
    if report.net_worth is not None:
        ws_sum.append(["Net Worth Start (Rs)", _money_str(report.net_worth.start_total)])
        ws_sum.append(["Net Worth End (Rs)", _money_str(report.net_worth.end_total)])
        ws_sum.append(["Net Worth Change (Rs)", _money_str(report.net_worth.change_rs)])

    # 2. Expenses by Category sheet
    ws_exp = wb.create_sheet("Expenses by Category")
    ws_exp.append(["Category", "Spent (Rs)", "Budget Limit (Rs)", "Remaining (Rs)", "% Used", "Status"])
    budget_by_cat = {b.category_name: b for b in report.budgets}
    for cat in report.expense_by_category:
        b = budget_by_cat.get(cat.category_name)
        ws_exp.append(
            [
                cat.category_name,
                _money_str(cat.total),
                _money_str(b.monthly_limit) if b else "",
                _money_str(b.remaining) if b else "",
                _money_str(b.pct_used) if b else "",
                b.status if b else "",
            ]
        )

    # 3. Transactions sheet
    ws_tx = wb.create_sheet("Transactions")
    ws_tx.append(
        [
            "ID",
            "Date",
            "Type",
            "Direction",
            "Account",
            "To Account",
            "Category",
            "Amount (Rs)",
            "Note",
            "Created At (IST)",
        ]
    )
    for tx in month_txs:
        ws_tx.append(
            [
                tx.id,
                tx.date.isoformat(),
                tx.type,
                tx.direction or "",
                tx.account_name,
                tx.to_account_name or "",
                tx.category_name or "",
                _money_str(tx.amount),
                tx.note or "",
                format_ist(tx.created_at) or "",
            ]
        )

    # 4. Portfolio sheet
    ws_port = wb.create_sheet("Portfolio")
    ws_port.append(
        [
            "Symbol",
            "Name",
            "Risk Tier",
            "Quantity Held",
            "Avg Buy Price (Rs)",
            "Current Price (Rs)",
            "Invested (Rs)",
            "Current Value (Rs)",
            "Unrealized P/L (Rs)",
            "Unrealized P/L (%)",
            "Realized P/L (Rs)",
            "Target (%)",
            "Actual (%)",
        ]
    )
    for item in portfolio.items:
        ws_port.append(
            [
                item.symbol,
                item.name,
                item.risk_tier,
                item.quantity_held,
                _money_str(item.average_buy_price),
                _money_str(item.current_price),
                _money_str(item.invested_amount),
                _money_str(item.current_value),
                _money_str(item.unrealized_pl),
                _money_str(item.unrealized_pl_pct),
                _money_str(item.realized_pl),
                _money_str(item.target_pct),
                _money_str(item.actual_pct),
            ]
        )
    ws_port.append([])
    ws_port.append(["Broker Cash (Rs)", _money_str(portfolio.broker_cash)])
    ws_port.append(["Total Invested (Rs)", _money_str(portfolio.total_invested)])
    ws_port.append(["Total Current Value (Rs)", _money_str(portfolio.total_current_value)])
    ws_port.append(["Total Unrealized P/L (Rs)", _money_str(portfolio.total_unrealized_pl)])
    ws_port.append(["Total Realized P/L (Rs)", _money_str(portfolio.total_realized_pl)])

    output = io.BytesIO()
    wb.save(output)
    return report.month, output.getvalue()
