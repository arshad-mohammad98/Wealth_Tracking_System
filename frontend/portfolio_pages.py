"""Streamlit pages for Phase 2 portfolio management."""

import datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import streamlit as st

from frontend.api_client import BackendAPIError, BackendClient
from frontend.formatting import format_inr

RISK_TIERS = ["safe", "moderate", "high"]


def _to_decimal(value: float | int | str | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    if isinstance(value, float):
        return Decimal(f"{value:.2f}")
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _dec_str(value: float | int | str | Decimal) -> str:
    return f"{_to_decimal(value):.2f}"


def _pl_style(value: Decimal | None) -> str:
    if value is None:
        return ""
    if value > Decimal("0.00"):
        return "color: #15803d; font-weight: 600;"
    if value < Decimal("0.00"):
        return "color: #b91c1c; font-weight: 600;"
    return ""


def render_portfolio_page(client: BackendClient) -> None:
    """Render the Portfolio overview, P/L table, and allocation drift status."""
    try:
        portfolio = client.get_portfolio()
    except BackendAPIError as exc:
        st.error(f"Failed to load portfolio: {exc}")
        return

    if warning := portfolio.get("target_pct_warning"):
        st.warning(warning)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Broker Cash", format_inr(portfolio["broker_cash"]))
    c2.metric("Invested Value", format_inr(portfolio["total_invested"]))
    c3.metric("Current Value", format_inr(portfolio["total_current_value"]))
    c4.metric(
        "Unrealized P/L",
        format_inr(portfolio["total_unrealized_pl"]),
        delta=f"{portfolio['total_unrealized_pl_pct']}%",
    )
    c5.metric("Realized P/L", format_inr(portfolio["total_realized_pl"]))

    items: list[dict[str, Any]] = portfolio.get("items", [])
    if not items:
        st.info("No stocks configured yet. Add stocks in 'Manage Stocks' to begin.")
        return

    rows: list[dict[str, Any]] = []
    unrealized_vals: list[Decimal | None] = []
    realized_vals: list[Decimal] = []
    drift_flags: list[bool] = []

    for item in items:
        cur_price = item.get("current_price")
        cur_val = item.get("current_value")
        unr_pl = item.get("unrealized_pl")
        unr_pct = item.get("unrealized_pl_pct")
        real_pl = _to_decimal(item["realized_pl"])
        unr_dec = _to_decimal(unr_pl) if unr_pl is not None else None

        unrealized_vals.append(unr_dec)
        realized_vals.append(real_pl)
        drift_flags.append(bool(item["drift_flag"]))

        rows.append(
            {
                "Symbol": item["symbol"],
                "Name": item["name"],
                "Risk": item["risk_tier"].capitalize(),
                "Qty": item["quantity_held"],
                "Avg Price": format_inr(item["average_buy_price"]),
                "Current Price": format_inr(cur_price) if cur_price is not None else "Not set",
                "Invested": format_inr(item["invested_amount"]),
                "Current Value": format_inr(cur_val) if cur_val is not None else "Not set",
                "Unrealized P/L (Rs)": format_inr(unr_pl) if unr_pl is not None else "-",
                "Unrealized P/L (%)": f"{unr_pct}%" if unr_pct is not None else "-",
                "Realized P/L": format_inr(real_pl),
                "Target %": f"{item['target_pct']}%",
                "Actual %": f"{item['actual_pct']}%",
                "Drift": f"{item['drift_pct']}%",
                "Drift Flag": "⚠️ DRIFT" if item["drift_flag"] else "OK",
            }
        )

    df = pd.DataFrame(rows)

    def _style_portfolio(frame: pd.DataFrame) -> pd.DataFrame:
        styles = pd.DataFrame("", index=frame.index, columns=frame.columns)
        for idx in frame.index:
            unr_style = _pl_style(unrealized_vals[idx])
            real_style = _pl_style(realized_vals[idx])
            styles.loc[idx, "Unrealized P/L (Rs)"] = unr_style
            styles.loc[idx, "Unrealized P/L (%)"] = unr_style
            styles.loc[idx, "Realized P/L"] = real_style
            if drift_flags[idx]:
                styles.loc[idx, "Drift Flag"] = "color: #b45309; font-weight: 700;"
        return styles

    styled = df.style.apply(_style_portfolio, axis=None)
    st.dataframe(styled, width="stretch", hide_index=True)
    st.caption(
        f"Portfolio Budget: {format_inr(portfolio['portfolio_budget'])} • "
        f"Drift Threshold: ±{portfolio['drift_threshold']} percentage points"
    )


def render_manage_stocks_page(client: BackendClient) -> None:
    """Render stock management, manual price updates, and portfolio budget settings."""
    try:
        stocks = client.get_stocks()
        settings = client.get_settings()
    except BackendAPIError as exc:
        st.error(f"Failed to load stocks or settings: {exc}")
        return

    active_total = sum(
        (_to_decimal(s["target_pct"]) for s in stocks if s["is_active"]),
        Decimal("0.00"),
    )
    if active_total != Decimal("100.00"):
        st.warning(
            f"Active stock target percentages currently sum to {active_total:.2f}% "
            "(expected 100.00%)."
        )

    st.subheader("Portfolio Settings")
    with st.form("portfolio_settings_form"):
        c1, c2 = st.columns(2)
        with c1:
            budget_input = st.number_input(
                "Portfolio Budget (Rs)",
                min_value=1.00,
                value=float(_to_decimal(settings["portfolio_budget"])),
                step=500.00,
                format="%.2f",
            )
        with c2:
            drift_input = st.number_input(
                "Drift Alert Threshold (%)",
                min_value=0.00,
                max_value=100.00,
                value=float(_to_decimal(settings["drift_threshold"])),
                step=0.50,
                format="%.2f",
            )
        save_settings = st.form_submit_button("Save Settings", type="primary")
    if save_settings:
        try:
            client.update_settings(
                {
                    "portfolio_budget": _dec_str(budget_input),
                    "drift_threshold": _dec_str(drift_input),
                }
            )
        except BackendAPIError as exc:
            st.error(str(exc))
        else:
            st.session_state["flash_success"] = "Updated portfolio settings."
            st.rerun()

    st.divider()
    col_add, col_edit = st.columns(2)

    with col_add:
        st.subheader("Add Stock")
        with st.form("add_stock_form"):
            symbol = st.text_input("Symbol (e.g., TCS)")
            name = st.text_input("Company Name")
            risk_tier = st.selectbox("Risk Tier", options=RISK_TIERS)
            target_pct = st.number_input(
                "Target %",
                min_value=0.00,
                max_value=100.00,
                value=25.00,
                step=5.00,
                format="%.2f",
            )
            init_price = st.number_input(
                "Initial Current Price (Rs, 0 to leave unset)",
                min_value=0.00,
                value=0.00,
                step=10.00,
                format="%.2f",
            )
            add_submitted = st.form_submit_button("Add Stock", type="primary")
        if add_submitted:
            payload: dict[str, Any] = {
                "symbol": symbol,
                "name": name,
                "risk_tier": risk_tier,
                "target_pct": _dec_str(target_pct),
            }
            if _to_decimal(init_price) > Decimal("0.00"):
                payload["current_price"] = _dec_str(init_price)
            try:
                created = client.create_stock(payload)
            except BackendAPIError as exc:
                st.error(str(exc))
            else:
                msg = f"Added stock {created['symbol']} ({created['name']})."
                if created.get("warning"):
                    msg += f" Note: {created['warning']}"
                st.session_state["flash_success"] = msg
                st.rerun()

    with col_edit:
        st.subheader("Edit Stock & Update Price")
        if not stocks:
            st.info("Add a stock first to edit details or update its price.")
        else:
            selected = st.selectbox(
                "Select Stock",
                options=stocks,
                format_func=lambda s: (
                    f"{s['symbol']} — {s['name']}"
                    + ("" if s["is_active"] else " (Inactive)")
                ),
                key="edit_stock_select",
            )
            cur_p = selected.get("current_price")
            default_p = float(_to_decimal(cur_p)) if cur_p is not None else 100.00

            with st.form(f"price_form_{selected['id']}"):
                new_price = st.number_input(
                    "Manual Current Price (Rs)",
                    min_value=0.01,
                    value=default_p if default_p > 0 else 100.00,
                    step=5.00,
                    format="%.2f",
                    key=f"price_val_{selected['id']}",
                )
                price_submitted = st.form_submit_button("Update Current Price")
            if price_submitted:
                try:
                    updated = client.update_stock_price(selected["id"], _dec_str(new_price))
                except BackendAPIError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["flash_success"] = (
                        f"Updated {updated['symbol']} price to "
                        f"{format_inr(updated['current_price'])}."
                    )
                    st.rerun()

            with st.form(f"edit_stock_form_{selected['id']}"):
                edit_symbol = st.text_input(
                    "Symbol", value=selected["symbol"], key=f"esym_{selected['id']}"
                )
                edit_name = st.text_input(
                    "Name", value=selected["name"], key=f"ename_{selected['id']}"
                )
                tier_idx = RISK_TIERS.index(selected["risk_tier"])
                edit_tier = st.selectbox(
                    "Risk Tier",
                    options=RISK_TIERS,
                    index=tier_idx,
                    key=f"etier_{selected['id']}",
                )
                edit_target = st.number_input(
                    "Target %",
                    min_value=0.00,
                    max_value=100.00,
                    value=float(_to_decimal(selected["target_pct"])),
                    step=5.00,
                    format="%.2f",
                    key=f"etgt_{selected['id']}",
                )
                edit_active = st.checkbox(
                    "Active", value=bool(selected["is_active"]), key=f"eact_{selected['id']}"
                )
                edit_submitted = st.form_submit_button("Save Stock Changes")
            if edit_submitted:
                try:
                    updated = client.update_stock(
                        selected["id"],
                        {
                            "symbol": edit_symbol,
                            "name": edit_name,
                            "risk_tier": edit_tier,
                            "target_pct": _dec_str(edit_target),
                            "is_active": edit_active,
                        },
                    )
                except BackendAPIError as exc:
                    st.error(str(exc))
                else:
                    msg = f"Updated {updated['symbol']}."
                    if updated.get("warning"):
                        msg += f" Note: {updated['warning']}"
                    st.session_state["flash_success"] = msg
                    st.rerun()

    if stocks:
        st.divider()
        st.subheader("Configured Stocks")
        table_df = pd.DataFrame(
            [
                {
                    "Symbol": s["symbol"],
                    "Name": s["name"],
                    "Risk Tier": s["risk_tier"].capitalize(),
                    "Target %": f"{s['target_pct']}%",
                    "Current Price": (
                        format_inr(s["current_price"]) if s["current_price"] is not None else "Not set"
                    ),
                    "Price Updated": s["price_updated_at"] or "-",
                    "Active": "Yes" if s["is_active"] else "No",
                }
                for s in stocks
            ]
        )
        st.dataframe(table_df, width="stretch", hide_index=True)


def render_trades_page(client: BackendClient) -> None:
    """Render Buy/Sell trade forms and trade history with delete."""
    try:
        portfolio = client.get_portfolio()
        stocks = client.get_stocks(active_only=True)
    except BackendAPIError as exc:
        st.error(f"Failed to load portfolio data: {exc}")
        return

    st.metric("Available Broker Cash", format_inr(portfolio["broker_cash"]))

    if not stocks:
        st.info("Add at least one active stock in 'Manage Stocks' before recording trades.")
        return

    buy_tab, sell_tab = st.tabs(["Buy", "Sell"])

    with buy_tab:
        with st.form("buy_trade_form"):
            stock = st.selectbox(
                "Stock",
                options=stocks,
                format_func=lambda s: f"{s['symbol']} — {s['name']}",
                key="buy_stock",
            )
            trade_date = st.date_input("Trade Date", value=datetime.date.today(), key="buy_date")
            quantity = st.number_input("Quantity", min_value=1, value=1, step=1, key="buy_qty")
            price = st.number_input(
                "Buy Price (Rs)", min_value=0.01, value=100.00, step=5.00, format="%.2f", key="buy_price"
            )
            charges = st.number_input(
                "Brokerage & Charges (Rs)",
                min_value=0.00,
                value=0.00,
                step=1.00,
                format="%.2f",
                key="buy_charges",
            )
            note = st.text_input("Note (optional)", key="buy_note")
            buy_submitted = st.form_submit_button("Record Buy", type="primary")
        if buy_submitted:
            try:
                created = client.create_stock_trade(
                    {
                        "stock_id": stock["id"],
                        "side": "buy",
                        "trade_date": trade_date.isoformat(),
                        "quantity": int(quantity),
                        "price": _dec_str(price),
                        "charges": _dec_str(charges),
                        "note": note or None,
                    }
                )
            except BackendAPIError as exc:
                st.error(str(exc))
            else:
                st.session_state["flash_success"] = (
                    f"Recorded BUY {created['quantity']} {created['stock_symbol']} "
                    f"(total cost {format_inr(created['total_amount'])})."
                )
                st.rerun()

    with sell_tab:
        with st.form("sell_trade_form"):
            stock = st.selectbox(
                "Stock",
                options=stocks,
                format_func=lambda s: f"{s['symbol']} — {s['name']}",
                key="sell_stock",
            )
            trade_date = st.date_input("Trade Date", value=datetime.date.today(), key="sell_date")
            quantity = st.number_input("Quantity", min_value=1, value=1, step=1, key="sell_qty")
            price = st.number_input(
                "Sell Price (Rs)", min_value=0.01, value=100.00, step=5.00, format="%.2f", key="sell_price"
            )
            charges = st.number_input(
                "Brokerage & Charges (Rs)",
                min_value=0.00,
                value=0.00,
                step=1.00,
                format="%.2f",
                key="sell_charges",
            )
            note = st.text_input("Note (optional)", key="sell_note")
            sell_submitted = st.form_submit_button("Record Sell", type="primary")
        if sell_submitted:
            try:
                created = client.create_stock_trade(
                    {
                        "stock_id": stock["id"],
                        "side": "sell",
                        "trade_date": trade_date.isoformat(),
                        "quantity": int(quantity),
                        "price": _dec_str(price),
                        "charges": _dec_str(charges),
                        "note": note or None,
                    }
                )
            except BackendAPIError as exc:
                st.error(str(exc))
            else:
                st.session_state["flash_success"] = (
                    f"Recorded SELL {created['quantity']} {created['stock_symbol']} "
                    f"(proceeds {format_inr(created['total_amount'])})."
                )
                st.rerun()

    st.divider()
    st.subheader("Trade History")

    all_stocks = client.get_stocks()
    with st.expander("Filters", expanded=True):
        f1, f2, f3 = st.columns(3)
        with f1:
            stock_opts: list[dict[str, Any] | None] = [None, *all_stocks]
            sel_stock = st.selectbox(
                "Stock",
                options=stock_opts,
                format_func=lambda s: "All Stocks" if s is None else f"{s['symbol']} — {s['name']}",
                key="tr_hist_stock",
            )
        with f2:
            sel_side = st.selectbox("Side", options=["All", "buy", "sell"], key="tr_hist_side")
        with f3:
            use_dates = st.checkbox("Filter by date range", value=False, key="tr_hist_use_dates")

        start_d: datetime.date | None = None
        end_d: datetime.date | None = None
        if use_dates:
            d1, d2 = st.columns(2)
            today = datetime.date.today()
            with d1:
                start_d = st.date_input("Start Date", value=today.replace(day=1), key="tr_hist_start")
            with d2:
                end_d = st.date_input("End Date", value=today, key="tr_hist_end")

    try:
        trades = client.list_stock_trades(
            stock_id=sel_stock["id"] if sel_stock else None,
            side=None if sel_side == "All" else sel_side,
            start_date=start_d,
            end_date=end_d,
        )
    except BackendAPIError as exc:
        st.error(f"Failed to load trade history: {exc}")
        return

    if not trades:
        st.info("No stock trades match the selected filters.")
        return

    headers = ["Date", "Side", "Symbol", "Qty", "Price", "Charges", "Total", "Note", "Action"]
    h_cols = st.columns([1.2, 0.8, 1.1, 0.7, 1.2, 1.1, 1.3, 1.6, 0.9])
    for col, title in zip(h_cols, headers):
        col.markdown(f"**{title}**")
    st.divider()

    for trade in trades:
        r_cols = st.columns([1.2, 0.8, 1.1, 0.7, 1.2, 1.1, 1.3, 1.6, 0.9])
        r_cols[0].write(trade["trade_date"])
        r_cols[1].write(trade["side"].upper())
        r_cols[2].write(trade["stock_symbol"])
        r_cols[3].write(str(trade["quantity"]))
        r_cols[4].write(format_inr(trade["price"]))
        r_cols[5].write(format_inr(trade["charges"]))
        r_cols[6].write(format_inr(trade["total_amount"]))
        r_cols[7].write(trade["note"] or "-")
        if r_cols[8].button("Delete", key=f"del_trade_{trade['id']}"):
            try:
                client.delete_stock_trade(trade["id"])
            except BackendAPIError as exc:
                st.error(f"Failed to delete trade #{trade['id']}: {exc}")
            else:
                st.session_state["flash_success"] = f"Deleted trade #{trade['id']}."
                st.rerun()


def render_affordability_page(client: BackendClient) -> None:
    """Render target-budget share affordability analysis per stock."""
    try:
        portfolio = client.get_portfolio()
    except BackendAPIError as exc:
        st.error(f"Failed to load affordability data: {exc}")
        return

    if warning := portfolio.get("target_pct_warning"):
        st.warning(warning)

    m1, m2 = st.columns(2)
    m1.metric("Portfolio Budget", format_inr(portfolio["portfolio_budget"]))
    m2.metric("Available Broker Cash", format_inr(portfolio["broker_cash"]))

    items = [item for item in portfolio.get("items", []) if item["is_active"]]
    if not items:
        st.info("No active stocks configured yet. Add stocks in 'Manage Stocks'.")
        return

    rows: list[dict[str, Any]] = []
    statuses: list[str] = []
    for item in items:
        cur_price = item.get("current_price")
        shares = item.get("shares_possible")
        cost = item.get("affordability_cost")
        leftover = item.get("leftover_cash")
        status = item["affordability_status"]
        statuses.append(status)

        rows.append(
            {
                "Symbol": item["symbol"],
                "Name": item["name"],
                "Target %": f"{item['target_pct']}%",
                "Target Amount": format_inr(item["target_amount"]),
                "Current Price": format_inr(cur_price) if cur_price is not None else "Not set",
                "Shares Possible": shares if shares is not None else "-",
                "Cost": format_inr(cost) if cost is not None else "-",
                "Leftover Cash": format_inr(leftover) if leftover is not None else "-",
                "Status": status,
            }
        )

    df = pd.DataFrame(rows)

    def _style_affordability(frame: pd.DataFrame) -> pd.DataFrame:
        styles = pd.DataFrame("", index=frame.index, columns=frame.columns)
        for idx, status in enumerate(statuses):
            if status == "NOT AFFORDABLE":
                styles.loc[idx, "Status"] = "color: #b91c1c; font-weight: 700;"
            elif status == "AFFORDABLE":
                styles.loc[idx, "Status"] = "color: #15803d; font-weight: 600;"
        return styles

    styled = df.style.apply(_style_affordability, axis=None)
    st.dataframe(styled, width="stretch", hide_index=True)
