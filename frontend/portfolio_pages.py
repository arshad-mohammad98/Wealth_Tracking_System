"""Streamlit pages for Phase 2 portfolio and Phase 3 live prices, rules, and alerts."""

import datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import streamlit as st

from frontend.api_client import BackendAPIError, BackendClient
from frontend.formatting import format_inr

RISK_TIERS = ["safe", "moderate", "high"]
RULE_TYPES = ["stop_loss", "trailing", "profit_target", "price_stale", "fetch_error"]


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


def _rule_status_style(status: str) -> str:
    if status == "OK":
        return "color: #15803d; font-weight: 700;"
    if status == "NEAR":
        return "color: #b45309; font-weight: 700;"
    if status == "TRIGGERED":
        return "color: #b91c1c; font-weight: 700;"
    return "color: #6b7280;"


def _freshness_style(freshness: str) -> str:
    if freshness == "FRESH":
        return "color: #15803d; font-weight: 600;"
    if freshness == "STALE":
        return "color: #b45309; font-weight: 700;"
    return "color: #6b7280;"


def render_monitoring_panel(client: BackendClient, *, key_prefix: str) -> None:
    """Render monitoring status summary, pause/resume toggle, and last/next run times."""
    try:
        mon = client.get_monitoring_status()
    except BackendAPIError as exc:
        st.error(f"Failed to load monitoring status: {exc}")
        return

    with st.container(border=True):
        c1, c2, c3, c4, c5 = st.columns([1.1, 1.4, 1.4, 1.1, 1.0])
        status_label = "PAUSED" if mon["is_paused"] else "RUNNING"
        c1.markdown(f"**Monitoring:** `{status_label}`")
        c1.caption(f"Interval: {mon['interval_minutes']} min")
        c2.markdown(f"**Last Run (IST):** {mon.get('last_run_at_ist') or 'Never'}")
        if mon.get("last_message"):
            c2.caption(mon["last_message"])
        c3.markdown(f"**Next Run (IST):** {mon.get('next_run_at_ist') or '-'}")
        c4.markdown(f"**Market Hours:** {'Open' if mon['market_hours_now'] else 'Closed'}")
        btn_label = "Resume Monitoring" if mon["is_paused"] else "Pause Monitoring"
        if c5.button(btn_label, key=f"{key_prefix}_toggle_mon"):
            try:
                client.update_settings({"monitoring_paused": not mon["is_paused"]})
            except BackendAPIError as exc:
                st.error(str(exc))
            else:
                state_txt = "resumed" if mon["is_paused"] else "paused"
                st.session_state["flash_success"] = f"Monitoring {state_txt}."
                st.rerun()

        stale = mon.get("stale_stocks", [])
        if stale and mon["market_hours_now"]:
            stale_syms = ", ".join(s["symbol"] for s in stale)
            st.warning(f"Stale or missing prices during market hours: {stale_syms}")


def render_portfolio_page(client: BackendClient) -> None:
    """Render Portfolio overview, Refresh Prices, stop-loss badges, and price chart."""
    render_monitoring_panel(client, key_prefix="portfolio")

    col_title, col_refresh = st.columns([3, 1])
    with col_title:
        st.subheader("Holdings & Stop-Loss Status")
    with col_refresh:
        if st.button("Refresh Prices", type="primary", key="portfolio_refresh_prices"):
            try:
                res = client.refresh_prices()
            except BackendAPIError as exc:
                st.error(f"Price refresh failed: {exc}")
            else:
                updated = ", ".join(res["updated_symbols"]) or "none"
                msg = (
                    f"Updated: {updated} | Alerts triggered: {res['alerts_created']} "
                    f"(Telegram sent: {res['alerts_sent_ok']})."
                )
                if res["skipped_symbols"]:
                    msg += f" Skipped: {res['skipped_symbols']}."
                if res["errors"]:
                    msg += f" Errors: {res['errors']}."
                st.session_state["flash_success"] = msg
                st.rerun()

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
    rule_statuses: list[str] = []
    freshness_vals: list[str] = []

    for item in items:
        cur_price = item.get("current_price")
        cur_val = item.get("current_value")
        unr_pl = item.get("unrealized_pl")
        unr_pct = item.get("unrealized_pl_pct")
        real_pl = _to_decimal(item["realized_pl"])
        unr_dec = _to_decimal(unr_pl) if unr_pl is not None else None
        stop_price = item.get("stop_loss_price")
        dist_stop = item.get("distance_to_stop_pct")
        rule_status = item["rule_status"]
        freshness = item["price_freshness"]

        unrealized_vals.append(unr_dec)
        realized_vals.append(real_pl)
        drift_flags.append(bool(item["drift_flag"]))
        rule_statuses.append(rule_status)
        freshness_vals.append(freshness)

        rows.append(
            {
                "Symbol": item["symbol"],
                "Name": item["name"],
                "Qty": item["quantity_held"],
                "Avg Price": format_inr(item["average_buy_price"]),
                "Current Price": format_inr(cur_price) if cur_price is not None else "Not set",
                "Freshness": freshness,
                "Invested": format_inr(item["invested_amount"]),
                "Current Value": format_inr(cur_val) if cur_val is not None else "Not set",
                "Unrealized P/L (Rs)": format_inr(unr_pl) if unr_pl is not None else "-",
                "Unrealized P/L (%)": f"{unr_pct}%" if unr_pct is not None else "-",
                "Realized P/L": format_inr(real_pl),
                "Stop-Loss": format_inr(stop_price) if stop_price is not None else "-",
                "Dist to Stop": f"{dist_stop}%" if dist_stop is not None else "-",
                "Rule Status": rule_status,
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
            styles.loc[idx, "Rule Status"] = _rule_status_style(rule_statuses[idx])
            styles.loc[idx, "Freshness"] = _freshness_style(freshness_vals[idx])
            if drift_flags[idx]:
                styles.loc[idx, "Drift Flag"] = "color: #b45309; font-weight: 700;"
        return styles

    styled = df.style.apply(_style_portfolio, axis=None)
    st.dataframe(styled, width="stretch", hide_index=True)
    st.caption(
        f"Portfolio Budget: {format_inr(portfolio['portfolio_budget'])} • "
        f"Drift Threshold: ±{portfolio['drift_threshold']} pp • "
        "Alert only: no automated orders are ever placed."
    )

    st.divider()
    st.subheader("Price History Chart")
    selected_item = st.selectbox(
        "Select Stock for Price Chart",
        options=items,
        format_func=lambda it: f"{it['symbol']} — {it['name']}",
        key="portfolio_chart_stock",
    )
    try:
        history = client.get_price_history(stock_id=selected_item["stock_id"])
    except BackendAPIError as exc:
        st.error(f"Could not load price history: {exc}")
        return

    if not history:
        st.info(f"No price history recorded yet for {selected_item['symbol']}.")
    else:
        chart_df = pd.DataFrame(
            [
                {
                    "Time (IST)": row["fetched_at_ist"],
                    "Price (Rs)": float(_to_decimal(row["price"])),
                }
                for row in history
            ]
        )
        st.line_chart(chart_df.set_index("Time (IST)")["Price (Rs)"])


def render_manage_stocks_page(client: BackendClient) -> None:
    """Render stock management, Yahoo symbols, manual price updates, and settings."""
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

    st.subheader("Portfolio & Monitoring Settings")
    with st.form("portfolio_settings_form"):
        c1, c2, c3 = st.columns(3)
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
        with c3:
            interval_input = st.number_input(
                "Monitor Interval (minutes)",
                min_value=1,
                max_value=1440,
                value=int(settings["monitor_interval_minutes"]),
                step=1,
            )
        save_settings = st.form_submit_button("Save Settings", type="primary")
    if save_settings:
        try:
            client.update_settings(
                {
                    "portfolio_budget": _dec_str(budget_input),
                    "drift_threshold": _dec_str(drift_input),
                    "monitor_interval_minutes": int(interval_input),
                }
            )
        except BackendAPIError as exc:
            st.error(str(exc))
        else:
            st.session_state["flash_success"] = "Updated portfolio and monitoring settings."
            st.rerun()

    st.divider()
    col_add, col_edit = st.columns(2)

    with col_add:
        st.subheader("Add Stock")
        with st.form("add_stock_form"):
            symbol = st.text_input("Symbol (e.g., RELIANCE)")
            yahoo_symbol = st.text_input("Yahoo Symbol (e.g., RELIANCE.NS)")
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
                "yahoo_symbol": yahoo_symbol or None,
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
        st.subheader("Edit Stock & Manual Price")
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
                edit_yahoo = st.text_input(
                    "Yahoo Symbol",
                    value=selected.get("yahoo_symbol") or "",
                    key=f"eysym_{selected['id']}",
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
                            "yahoo_symbol": edit_yahoo or None,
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
                    "Yahoo Symbol": s.get("yahoo_symbol") or "-",
                    "Name": s["name"],
                    "Risk Tier": s["risk_tier"].capitalize(),
                    "Target %": f"{s['target_pct']}%",
                    "Current Price": (
                        format_inr(s["current_price"]) if s["current_price"] is not None else "Not set"
                    ),
                    "Highest Since Buy": (
                        format_inr(s["highest_price_since_buy"])
                        if s.get("highest_price_since_buy") is not None
                        else "-"
                    ),
                    "Price Updated (IST)": s.get("price_updated_at_ist") or "-",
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


def render_rules_page(client: BackendClient) -> None:
    """Render stop-loss, trailing stop, and profit-target rules per stock."""
    render_monitoring_panel(client, key_prefix="rules")
    st.info(
        "Default stop-loss by risk tier: **Safe: 5%**, **Moderate: 8%**, **High: 15%**. "
        "Alert only — no orders are ever placed."
    )

    try:
        stocks = client.get_stocks()
    except BackendAPIError as exc:
        st.error(f"Failed to load stocks: {exc}")
        return

    if not stocks:
        st.info("Add stocks in 'Manage Stocks' first to configure rules.")
        return

    selected = st.selectbox(
        "Select Stock",
        options=stocks,
        format_func=lambda s: f"{s['symbol']} — {s['name']} ({s['risk_tier']})",
        key="rules_select_stock",
    )

    try:
        rule = client.get_stock_rule(selected["id"])
    except BackendAPIError as exc:
        st.error(f"Failed to load rule for {selected['symbol']}: {exc}")
        return

    with st.form(f"rule_form_{selected['id']}"):
        c1, c2, c3 = st.columns(3)
        with c1:
            sl_pct = st.number_input(
                "Stop-Loss %",
                min_value=0.01,
                max_value=99.00,
                value=float(_to_decimal(rule["stop_loss_pct"])),
                step=0.50,
                format="%.2f",
            )
        with c2:
            tr_val = float(_to_decimal(rule["trailing_pct"])) if rule.get("trailing_pct") else 0.00
            tr_pct = st.number_input(
                "Trailing Stop % (0 = disabled)",
                min_value=0.00,
                max_value=99.00,
                value=tr_val,
                step=0.50,
                format="%.2f",
            )
        with c3:
            pt_val = (
                float(_to_decimal(rule["profit_target_pct"]))
                if rule.get("profit_target_pct")
                else 0.00
            )
            pt_pct = st.number_input(
                "Profit Target % (0 = disabled)",
                min_value=0.00,
                max_value=1000.00,
                value=pt_val,
                step=1.00,
                format="%.2f",
            )

        c4, c5 = st.columns(2)
        with c4:
            cooldown = st.number_input(
                "Cooldown Hours",
                min_value=0,
                max_value=720,
                value=int(rule["cooldown_hours"]),
                step=1,
            )
        with c5:
            is_active = st.checkbox("Rule Active", value=bool(rule["is_active"]))

        save_rule = st.form_submit_button("Save Rule", type="primary")

    if save_rule:
        payload: dict[str, Any] = {
            "stop_loss_pct": _dec_str(sl_pct),
            "trailing_pct": _dec_str(tr_pct) if _to_decimal(tr_pct) > Decimal("0") else None,
            "profit_target_pct": _dec_str(pt_pct) if _to_decimal(pt_pct) > Decimal("0") else None,
            "cooldown_hours": int(cooldown),
            "is_active": is_active,
        }
        try:
            client.update_stock_rule(selected["id"], payload)
        except BackendAPIError as exc:
            st.error(str(exc))
        else:
            st.session_state["flash_success"] = f"Saved rule for {selected['symbol']}."
            st.rerun()

    col_info, col_reset = st.columns([3, 1])
    col_info.caption(f"Last alerted (IST): {rule.get('last_alerted_at_ist') or 'Never'}")
    if col_reset.button("Reset Alert Cooldown", key=f"reset_rule_{rule['id']}"):
        try:
            client.reset_rule(rule["id"])
        except BackendAPIError as exc:
            st.error(str(exc))
        else:
            st.session_state["flash_success"] = f"Cleared alert cooldown for {selected['symbol']}."
            st.rerun()

    st.divider()
    st.subheader("All Stock Rules")
    summary_rows = []
    for s in stocks:
        try:
            r = client.get_stock_rule(s["id"])
        except BackendAPIError:
            continue
        summary_rows.append(
            {
                "Symbol": r["stock_symbol"],
                "Risk Tier": r["risk_tier"].capitalize(),
                "Stop-Loss %": f"{r['stop_loss_pct']}%",
                "Trailing %": f"{r['trailing_pct']}%" if r.get("trailing_pct") else "-",
                "Profit Target %": (
                    f"{r['profit_target_pct']}%" if r.get("profit_target_pct") else "-"
                ),
                "Cooldown (h)": r["cooldown_hours"],
                "Active": "Yes" if r["is_active"] else "No",
                "Last Alerted (IST)": r.get("last_alerted_at_ist") or "Never",
            }
        )
    if summary_rows:
        st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)


def render_alerts_page(client: BackendClient) -> None:
    """Render alert history table with filters and a Send Test Alert button."""
    col_head, col_btn = st.columns([3, 1])
    col_head.subheader("Alerts Log")
    if col_btn.button("Send Test Alert", type="primary", key="send_test_alert_btn"):
        try:
            res = client.send_test_alert()
        except BackendAPIError as exc:
            st.error(f"Test alert failed: {exc}")
        else:
            if res["sent_ok"]:
                st.success(res["detail"])
            else:
                st.warning(res["detail"])

    try:
        stocks = client.get_stocks()
    except BackendAPIError as exc:
        st.error(f"Failed to load stocks: {exc}")
        return

    with st.expander("Filters", expanded=True):
        f1, f2, f3 = st.columns(3)
        with f1:
            stock_opts: list[dict[str, Any] | None] = [None, *stocks]
            sel_stock = st.selectbox(
                "Stock",
                options=stock_opts,
                format_func=lambda s: "All Stocks" if s is None else f"{s['symbol']} — {s['name']}",
                key="alerts_filter_stock",
            )
        with f2:
            sel_rule_type = st.selectbox(
                "Rule Type",
                options=["All", *RULE_TYPES],
                key="alerts_filter_type",
            )
        with f3:
            use_dates = st.checkbox("Filter by date range", value=False, key="alerts_use_dates")

        start_d: datetime.date | None = None
        end_d: datetime.date | None = None
        if use_dates:
            d1, d2 = st.columns(2)
            today = datetime.date.today()
            with d1:
                start_d = st.date_input("Start Date", value=today.replace(day=1), key="alerts_start")
            with d2:
                end_d = st.date_input("End Date", value=today, key="alerts_end")

    try:
        alerts = client.list_alerts(
            stock_id=sel_stock["id"] if sel_stock else None,
            rule_type=None if sel_rule_type == "All" else sel_rule_type,
            start_date=start_d,
            end_date=end_d,
        )
    except BackendAPIError as exc:
        st.error(f"Failed to load alerts: {exc}")
        return

    if not alerts:
        st.info("No alerts logged for the selected filters.")
        return

    df = pd.DataFrame(
        [
            {
                "Time (IST)": a["created_at_ist"],
                "Stock": f"{a['stock_symbol']} ({a['stock_name']})",
                "Rule Type": a["rule_type"],
                "Trigger Price": (
                    format_inr(a["trigger_price"]) if a.get("trigger_price") is not None else "-"
                ),
                "Reference Price": (
                    format_inr(a["reference_price"])
                    if a.get("reference_price") is not None
                    else "-"
                ),
                "Change %": f"{a['change_pct']}%" if a.get("change_pct") is not None else "-",
                "Sent OK": "Yes" if a["sent_ok"] else "No",
                "Message": a["message"],
            }
            for a in alerts
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)
