"""Streamlit frontend entrypoint for Wealth_Tracking_System."""

import datetime
from decimal import Decimal
import os
from pathlib import Path
import sys
from typing import Any

import pandas as pd
import requests
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from frontend.api_client import BackendAPIError, BackendClient  # noqa: E402
from frontend.formatting import format_inr  # noqa: E402
from frontend.portfolio_pages import (  # noqa: E402
    render_affordability_page,
    render_alerts_page,
    render_manage_stocks_page,
    render_portfolio_page,
    render_rules_page,
    render_trades_page,
)

DEFAULT_BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
DATE_PRESETS = ["This week", "This month", "Last 30 days", "Custom"]
PAGES = [
    "Dashboard",
    "Add Transaction",
    "History",
    "Portfolio",
    "Manage Stocks",
    "Trades",
    "Affordability",
    "Rules",
    "Alerts",
]


def fetch_health(backend_url: str, timeout: float = 5.0) -> dict[str, Any]:
    """Call the backend /health endpoint and return its JSON payload."""
    endpoint = f"{backend_url.rstrip('/')}/health"
    response = requests.get(endpoint, timeout=timeout)
    response.raise_for_status()
    return response.json()


def resolve_date_range(
    preset: str,
    today: datetime.date | None = None,
) -> tuple[datetime.date, datetime.date]:
    """Resolve a dashboard date range preset into (start_date, end_date)."""
    ref = today or datetime.date.today()
    if preset == "This week":
        return ref - datetime.timedelta(days=ref.weekday()), ref
    if preset == "This month":
        return ref.replace(day=1), ref
    if preset == "Last 30 days":
        return ref - datetime.timedelta(days=29), ref
    return ref.replace(day=1), ref


def _to_decimal(value: float | int | str | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    if isinstance(value, float):
        return Decimal(f"{value:.2f}")
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _decimal_str(value: float | int | str | Decimal) -> str:
    return f"{_to_decimal(value):.2f}"


def _show_flash_messages() -> None:
    if msg := st.session_state.pop("flash_success", None):
        st.success(msg)
    if err := st.session_state.pop("flash_error", None):
        st.error(err)


def _render_sidebar(default_url: str) -> tuple[str, BackendClient, bool]:
    with st.sidebar:
        page = st.radio("Navigation", PAGES, key="nav_page")
        st.divider()
        st.header("Connection")
        backend_url = st.text_input("Backend URL", value=default_url).strip()
        client = BackendClient(backend_url or default_url)

        if st.button("Refresh Status"):
            st.rerun()

        if not backend_url:
            st.warning("Enter a valid backend URL.")
            return page, client, False

        try:
            health_payload = client.get_health()
        except BackendAPIError as exc:
            st.error(f"Backend offline: {exc}")
            return page, client, False

        if health_payload.get("status") == "ok" and health_payload.get("database") == "connected":
            st.success("Backend healthy • Database connected")
            return page, client, True

        st.warning(f"Unexpected health status: {health_payload}")
        return page, client, True


def _render_dashboard(client: BackendClient) -> None:
    try:
        summary = client.get_summary()
    except BackendAPIError as exc:
        st.error(f"Failed to load summary: {exc}")
        return

    top1, top2, top3 = st.columns(3)
    top1.metric("Total Net Worth", format_inr(summary["total_net_worth"]))
    top2.metric("Broker Cash", format_inr(summary["broker_cash"]))
    top3.metric("Stock Holdings Value", format_inr(summary["holdings_value"]))

    st.subheader("Buckets")
    accounts: list[dict[str, Any]] = summary.get("accounts", [])
    for row_start in range(0, len(accounts), 3):
        cols = st.columns(3)
        for idx, acc in enumerate(accounts[row_start : row_start + 3]):
            with cols[idx]:
                with st.container(border=True):
                    st.markdown(f"**{acc['name']}**")
                    st.caption(f"{acc['type'].upper()} — {acc['purpose']}")
                    st.markdown(f"### {format_inr(acc['current_balance'])}")

    st.divider()
    st.subheader("Income vs Expense")

    preset = st.radio("Date Range", DATE_PRESETS, horizontal=True, index=1)
    today = datetime.date.today()
    default_start, default_end = resolve_date_range(preset, today=today)

    if preset == "Custom":
        col1, col2 = st.columns(2)
        with col1:
            start_date = st.date_input("Start Date", value=default_start, key="dash_start")
        with col2:
            end_date = st.date_input("End Date", value=default_end, key="dash_end")
    else:
        start_date, end_date = default_start, default_end
        st.caption(f"Showing {start_date.isoformat()} to {end_date.isoformat()}")

    try:
        report = client.get_period_report(start_date=start_date, end_date=end_date)
    except BackendAPIError as exc:
        st.error(f"Could not load period report: {exc}")
        return

    m1, m2, m3 = st.columns(3)
    m1.metric("Total Income", format_inr(report["total_income"]))
    m2.metric("Total Expense", format_inr(report["total_expense"]))
    m3.metric("Net", format_inr(report["net"]))

    expense_rows = report.get("expense_by_category", [])
    if expense_rows:
        st.markdown("**Expense Breakdown by Category**")
        df = pd.DataFrame(
            [
                {
                    "Category": row["category_name"],
                    "Total": format_inr(row["total"]),
                }
                for row in expense_rows
            ]
        )
        st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.info("No expenses recorded in this date range.")


def _submit_transaction(client: BackendClient, payload: dict[str, Any], success_msg: str) -> None:
    try:
        client.create_transaction(payload)
    except BackendAPIError as exc:
        st.error(str(exc))
        return
    st.session_state["flash_success"] = success_msg
    st.rerun()


def _render_add_transaction(client: BackendClient) -> None:
    try:
        accounts = client.get_accounts()
        categories = client.get_categories()
    except BackendAPIError as exc:
        st.error(f"Failed to load accounts or categories: {exc}")
        return

    if not accounts:
        st.warning("No active accounts found.")
        return

    income_cats = [c for c in categories if c["kind"] == "income"]
    expense_cats = [c for c in categories if c["kind"] == "expense"]
    cash_accounts = [a for a in accounts if a["type"] == "cash"]

    tx_tab_income, tx_tab_expense, tx_tab_transfer, tx_tab_cash = st.tabs(
        ["Income", "Expense", "Transfer", "Cash Count"]
    )

    with tx_tab_income:
        with st.form("income_form"):
            tx_date = st.date_input("Date", value=datetime.date.today(), key="inc_date")
            account = st.selectbox(
                "Account",
                options=accounts,
                format_func=lambda a: f"{a['name']} ({format_inr(a['current_balance'])})",
                key="inc_acc",
            )
            cat_options: list[dict[str, Any] | None] = [*income_cats, None]
            category = st.selectbox(
                "Category",
                options=cat_options,
                format_func=lambda c: c["name"] if c else "Uncategorized",
                key="inc_cat",
            )
            amount = st.number_input(
                "Amount (Rs)", min_value=0.01, value=100.00, step=100.00, format="%.2f", key="inc_amt"
            )
            note = st.text_input("Note (optional)", key="inc_note")
            submitted = st.form_submit_button("Add Income", type="primary")
        if submitted:
            payload = {
                "date": tx_date.isoformat(),
                "amount": _decimal_str(amount),
                "type": "income",
                "account_id": account["id"],
                "category_id": category["id"] if category else None,
                "note": note or None,
            }
            _submit_transaction(
                client,
                payload,
                f"Recorded income of {format_inr(amount)} in {account['name']}.",
            )

    with tx_tab_expense:
        with st.form("expense_form"):
            tx_date = st.date_input("Date", value=datetime.date.today(), key="exp_date")
            account = st.selectbox(
                "Account",
                options=accounts,
                format_func=lambda a: f"{a['name']} ({format_inr(a['current_balance'])})",
                key="exp_acc",
            )
            cat_options = [*expense_cats, None]
            category = st.selectbox(
                "Category",
                options=cat_options,
                format_func=lambda c: c["name"] if c else "Uncategorized",
                key="exp_cat",
            )
            amount = st.number_input(
                "Amount (Rs)", min_value=0.01, value=100.00, step=50.00, format="%.2f", key="exp_amt"
            )
            note = st.text_input("Note (optional)", key="exp_note")
            submitted = st.form_submit_button("Add Expense", type="primary")
        if submitted:
            payload = {
                "date": tx_date.isoformat(),
                "amount": _decimal_str(amount),
                "type": "expense",
                "account_id": account["id"],
                "category_id": category["id"] if category else None,
                "note": note or None,
            }
            _submit_transaction(
                client,
                payload,
                f"Recorded expense of {format_inr(amount)} from {account['name']}.",
            )

    with tx_tab_transfer:
        with st.form("transfer_form"):
            tx_date = st.date_input("Date", value=datetime.date.today(), key="tr_date")
            from_acc = st.selectbox(
                "From Account",
                options=accounts,
                format_func=lambda a: f"{a['name']} ({format_inr(a['current_balance'])})",
                key="tr_from",
            )
            default_to_idx = 1 if len(accounts) > 1 else 0
            to_acc = st.selectbox(
                "To Account",
                options=accounts,
                index=default_to_idx,
                format_func=lambda a: f"{a['name']} ({format_inr(a['current_balance'])})",
                key="tr_to",
            )
            amount = st.number_input(
                "Amount (Rs)", min_value=0.01, value=100.00, step=100.00, format="%.2f", key="tr_amt"
            )
            note = st.text_input("Note (optional)", key="tr_note")
            submitted = st.form_submit_button("Transfer Funds", type="primary")
        if submitted:
            payload = {
                "date": tx_date.isoformat(),
                "amount": _decimal_str(amount),
                "type": "transfer",
                "account_id": from_acc["id"],
                "to_account_id": to_acc["id"],
                "note": note or None,
            }
            _submit_transaction(
                client,
                payload,
                f"Transferred {format_inr(amount)} from {from_acc['name']} to {to_acc['name']}.",
            )

    with tx_tab_cash:
        if not cash_accounts:
            st.info("No active cash accounts available.")
            return

        cash_acc = st.selectbox(
            "Cash Bucket",
            options=cash_accounts,
            format_func=lambda a: f"{a['name']} — {a['purpose']}",
            key="cc_acc",
        )
        current_bal = Decimal(str(cash_acc["current_balance"])).quantize(Decimal("0.01"))
        st.metric("Current Recorded Balance", format_inr(current_bal))

        counted_key = f"cc_counted_{cash_acc['id']}"
        last_bal_key = f"cc_last_bal_{cash_acc['id']}"
        if st.session_state.get(last_bal_key) != str(current_bal):
            st.session_state[counted_key] = float(current_bal)
            st.session_state[last_bal_key] = str(current_bal)

        tx_date = st.date_input("Count Date", value=datetime.date.today(), key="cc_date")
        counted = st.number_input(
            "Counted Amount (Rs)",
            min_value=0.00,
            step=10.00,
            format="%.2f",
            key=counted_key,
        )
        counted_dec = _to_decimal(counted)
        diff = (counted_dec - current_bal).quantize(Decimal("0.01"))

        if diff > Decimal("0.00"):
            st.info(f"Adjustment to record: +{format_inr(diff)} (plus)")
        elif diff < Decimal("0.00"):
            st.info(f"Adjustment to record: -{format_inr(abs(diff))} (minus)")
        else:
            st.success("Counted amount matches the current recorded balance.")

        note = st.text_input(
            "Note (optional)",
            placeholder="Manual cash count reconciliation",
            key="cc_note",
        )
        if st.button("Record Cash Count Adjustment", type="primary"):
            if diff == Decimal("0.00"):
                st.info("No adjustment needed because the difference is Rs 0.00.")
            else:
                direction = "plus" if diff > Decimal("0.00") else "minus"
                payload = {
                    "date": tx_date.isoformat(),
                    "amount": f"{abs(diff):.2f}",
                    "type": "adjustment",
                    "direction": direction,
                    "account_id": cash_acc["id"],
                    "note": note or "Manual cash count",
                }
                _submit_transaction(
                    client,
                    payload,
                    f"Adjusted {cash_acc['name']} to {format_inr(counted_dec)}.",
                )


def _format_tx_amount(tx: dict[str, Any]) -> str:
    formatted = format_inr(tx["amount"])
    if tx["type"] == "adjustment":
        sign = "+" if tx.get("direction") == "plus" else "-"
        return f"{sign}{formatted}"
    if tx["type"] == "expense":
        return f"-{formatted}"
    if tx["type"] == "income":
        return f"+{formatted}"
    return formatted


def _render_history(client: BackendClient) -> None:
    try:
        accounts = client.get_accounts()
        categories = client.get_categories()
    except BackendAPIError as exc:
        st.error(f"Failed to load filter options: {exc}")
        return

    with st.expander("Filters", expanded=True):
        f1, f2, f3 = st.columns(3)
        with f1:
            acc_options: list[dict[str, Any] | None] = [None, *accounts]
            sel_acc = st.selectbox(
                "Account",
                options=acc_options,
                format_func=lambda a: "All Accounts" if a is None else a["name"],
                key="hist_acc",
            )
        with f2:
            sel_type = st.selectbox(
                "Type",
                options=["All", "income", "expense", "transfer", "adjustment"],
                key="hist_type",
            )
        with f3:
            cat_options: list[dict[str, Any] | None] = [None, *categories]
            sel_cat = st.selectbox(
                "Category",
                options=cat_options,
                format_func=lambda c: "All Categories" if c is None else f"{c['name']} ({c['kind']})",
                key="hist_cat",
            )

        use_dates = st.checkbox("Filter by date range", value=False, key="hist_use_dates")
        start_date: datetime.date | None = None
        end_date: datetime.date | None = None
        if use_dates:
            d1, d2 = st.columns(2)
            today = datetime.date.today()
            with d1:
                start_date = st.date_input("Start Date", value=today.replace(day=1), key="hist_start")
            with d2:
                end_date = st.date_input("End Date", value=today, key="hist_end")

    try:
        transactions = client.list_transactions(
            start_date=start_date,
            end_date=end_date,
            account_id=sel_acc["id"] if sel_acc else None,
            tx_type=None if sel_type == "All" else sel_type,
            category_id=sel_cat["id"] if sel_cat else None,
        )
    except BackendAPIError as exc:
        st.error(f"Failed to load transactions: {exc}")
        return

    if not transactions:
        st.info("No transactions match the selected filters.")
        return

    header_cols = st.columns([1.2, 1.1, 1.6, 1.6, 1.4, 2.0, 0.9])
    for col, title in zip(
        header_cols,
        ["Date", "Type", "Account", "Category / To", "Amount", "Note", "Action"],
    ):
        col.markdown(f"**{title}**")
    st.divider()

    for tx in transactions:
        row_cols = st.columns([1.2, 1.1, 1.6, 1.6, 1.4, 2.0, 0.9])
        row_cols[0].write(tx["date"])
        row_cols[1].write(tx["type"].capitalize())
        row_cols[2].write(tx["account_name"])
        if tx["type"] == "transfer":
            row_cols[3].write(f"→ {tx['to_account_name'] or '-'}")
        else:
            row_cols[3].write(tx["category_name"] or "-")
        row_cols[4].write(_format_tx_amount(tx))
        row_cols[5].write(tx["note"] or "-")
        if row_cols[6].button("Delete", key=f"del_tx_{tx['id']}"):
            try:
                client.delete_transaction(tx["id"])
            except BackendAPIError as exc:
                st.error(f"Failed to delete transaction #{tx['id']}: {exc}")
            else:
                st.session_state["flash_success"] = f"Deleted transaction #{tx['id']}."
                st.rerun()


def main() -> None:
    """Render the Wealth_Tracking_System Streamlit application."""
    st.set_page_config(
        page_title="Wealth_Tracking_System",
        layout="wide",
    )
    st.title("Wealth_Tracking_System")
    st.caption("Money Tracker, Portfolio Manager & Stop-Loss Alerts (Alert Only)")

    _show_flash_messages()
    page, client, is_online = _render_sidebar(DEFAULT_BACKEND_URL)

    if not is_online:
        st.info("Start the FastAPI backend to load accounts, balances, and portfolio data.")
        return

    if page == "Dashboard":
        _render_dashboard(client)
    elif page == "Add Transaction":
        _render_add_transaction(client)
    elif page == "History":
        _render_history(client)
    elif page == "Portfolio":
        render_portfolio_page(client)
    elif page == "Manage Stocks":
        render_manage_stocks_page(client)
    elif page == "Trades":
        render_trades_page(client)
    elif page == "Affordability":
        render_affordability_page(client)
    elif page == "Rules":
        render_rules_page(client)
    elif page == "Alerts":
        render_alerts_page(client)


if __name__ == "__main__":
    main()
