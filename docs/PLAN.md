# Wealth_Tracking_System — Project Plan

## Overview

`Wealth_Tracking_System` is a personal wealth management system built with FastAPI, SQLAlchemy, MySQL, APScheduler, and React (Vite) to organize cash and investment accounts into dedicated buckets, manage a target stock portfolio allocation, track live prices, and send alert-only stop-loss notifications via Telegram.

---

## Buckets

Funds are separated into six distinct buckets by purpose:

1. **Bank A** — Broker funding only
2. **Bank B** — Daily expenses
3. **Bank C** — Emergency fund
4. **Broker Account** — Investment and trading account (`Broker cash` tracks uninvested funds separately from stock holdings)
5. **Cash Reserve** — Physical backup cash at home
6. **Petty Cash** — Everyday cash on hand

---

## Portfolio Allocation Target

Default portfolio budget of **Rs 3,000** (configurable via `settings`) split across risk tiers:

| Holding | Risk Profile | Target Allocation | Target Amount (Rs 3,000 base) | Default Stop-Loss |
| :--- | :--- | :---: | :---: | :---: |
| Stock 1 | Safe | 40% | Rs 1,200 | 5% |
| Stock 2 | Moderate | 25% | Rs 750 | 8% |
| Stock 3 | Moderate | 25% | Rs 750 | 8% |
| Stock 4 | High risk | 10% | Rs 300 | 15% |
| **Total** | | **100%** | **Rs 3,000** | |

---

## Implementation Phases

### Phase 1 — Money Tracker Core (Implemented)
- MySQL (`InnoDB`, `utf8mb4`) persistence for `accounts`, `categories`, and `transactions` (with `direction` for cash-count adjustments)
- Atomic balance validation and concurrent overspend protection (`SELECT ... FOR UPDATE`)
- Income/expense/transfer/cash-count ledger, period income vs. expense reports, and transaction history with filters and safe delete

### Phase 2 — Portfolio Manager with Manual Entry (Implemented)
- `stocks`, `stock_trades`, and `settings` tables in MySQL
- Separate **Broker cash** vs. **Invested value** tracking and double-count-free net worth in `/summary`
- Average-cost holding valuation, unrealized P/L (Rs and %), and realized P/L (accounting for buy/sell charges)
- Allocation engine with editable portfolio budget, target allocation warnings, drift threshold detection, and share affordability (`NOT AFFORDABLE` detection)

### Phase 3 — Live Prices & Stop-Loss Alerts (Alert Only) (Implemented)
- `stop_loss_rules`, `price_history`, and `alerts_log` tables, plus `stocks.yahoo_symbol` and `stocks.highest_price_since_buy`
- Batch live price fetching via `yfinance` with bad-data protection (`<= 0` rejected; `> 30%` jumps require a second confirming fetch before saving) and manual price fallback
- Pure rule engine supporting fixed stop-loss, trailing stop (tracking/resetting `highest_price_since_buy`), profit targets, cooldown windows, and `OK` / `NEAR` / `TRIGGERED` badges
- APScheduler market-hours monitoring (Mon–Fri `09:15–15:30` IST) with pause/resume setting, UTC storage + IST display, and Telegram Bot API alerts (**alert only; no orders are ever placed**)

### Phase 4A (Part 1) — Goals with Deadlines (Implemented)
- `goals` and `goal_reminders_sent` tables in MySQL (`Numeric(12,2)` targets, priority ordering, unique `(goal_id, reminder_type)`)
- Pure pace & projection engine computing remaining amount, days left, required per day/week/month, 90-day average daily net pace, projected completion date (or `"not reachable at current pace"`), and status (`ahead`, `on_track`, `behind`, `completed`, `missed`, `cancelled`)
- Auto-completion (`completed_at` recorded once) and missed-deadline handling with recovery suggestions (new suggested deadline and higher monthly savings amount)
- Daily `09:00 Asia/Kolkata` APScheduler job with once-per-type Telegram reminders (`d30`, `d7`, `d0`, `missed`), independent `goal_reminders_enabled` setting, and manual `POST /jobs/daily/run` trigger

### Phase 4A (Part 2) — Recurring Transfer Reminders (Implemented)
- `recurring_transfers` and `recurring_occurrences` tables in MySQL (`Numeric(12,2)` amounts, `monthly` day 1–28 / `weekly` weekday 0–6, unique `(recurring_id, due_date)`)
- **Manual Confirmation Only:** Never moves real money; the daily `09:00 Asia/Kolkata` job idempotently generates pending occurrences for the next 35 days and sends Telegram reminders on each due date and once more 2 days later if still pending (`recurring_reminders_enabled` setting)
- **Mark done** (with optional amount/date override) records a normal transfer transaction through the atomic ledger service (`note: "Recurring: <name>"`) and leaves failed validations `pending`; **Skip** records no transaction; editing or deleting a schedule affects only pending future/today occurrences while preserving `done` history
- `GET /dashboard/upcoming` aggregates the next 30 days of pending transfers and active goal deadlines chronologically

### Phase 4B (Part 1) — Rebalancing Suggestions, Category Budgets & Low-Balance Alerts (Implemented)
- Pure portfolio rebalancing engine (`backend/services/rebalance.py`): computes `total_portfolio_value = holdings + broker_cash`, target allocations, drift checks against `drift_threshold`, minimum trade value filtering (`min_trade_value`, default Rs 500), stale/missing price skips, target-allocation sum warnings, SELL-first whole-share liquidation with estimated charges (`estimated_charges_pct`) and tax reminder notes (`"Tax impact not calculated. Check holding period and rules."`), BUY capping within `broker_cash + net_sell_proceeds` (reducing largest underweights when cash is short), and `"Suggestions only. No orders are placed."` enforcement
- `budgets`, `budget_alerts_sent`, and `balance_alerts` tables in MySQL (`Numeric(12,2)` thresholds, unique `(budget_id, month, level)`)
- Expense-only monthly category budgets (`OK` / `WARNING >= 80%` / `OVER >= 100%`) and bucket minimum-balance checks triggered on expense saves and in the daily `09:00 Asia/Kolkata` job, sending non-crashing Telegram alerts once per level per month for budgets and respecting a 24-hour `last_alerted_at` cooldown for low-balance alerts

### Phase 4B (Part 2) — Emergency Fund, Net Worth History & Reports (Implemented)
- **Emergency Fund Tracker (`backend/services/emergency.py`):** Configurable `target_months` (default `6`), `lookback_months` (default `3`), counted accounts (default `Bank C`, supports adding `Cash Reserve` or other active buckets), and optional `manual_monthly_expense` override; scales shorter histories to 30 days, returns `"not enough data"` when zero expenses exist without override, computes shortfall, months covered, `Safe` / `Building` / `Low` status, and creates a linked `Goal` on Bank C
- **Net Worth History (`net_worth_snapshots`):** Daily `09:00 Asia/Kolkata` snapshot (plus `POST /snapshots/run`), storing `bank_total`, `cash_total`, `broker_cash`, `holdings_value`, and `total` idempotently per day without double-counting Broker Account balance; UI states honestly that history starts from the first saved snapshot
- **Monthly Reports & Exports (`backend/services/reports.py`):** Unified `GET /reports/monthly?month=YYYY-MM` (reusing ledger/budget/goal/portfolio calculations, savings rate handling zero income cleanly, MoM comparison, top 5 expenses, net worth span), `GET /reports/net-worth`, filtered `transactions.csv` export, and 4-sheet `monthly.xlsx` workbook (`Summary`, `Expenses by Category`, `Transactions`, `Portfolio`) with two-decimal money formatting

### Frontend — React + Vite SPA (Implemented)
- Replaced Streamlit with a responsive React + Vite (`react-router-dom`, `recharts`) web app featuring collapsible sidebar navigation, dark/light mode, `/health` offline detection banner, and exact `BigInt`/`Intl.NumberFormat("en-IN")` Indian Rupee formatting
- Pages: **Dashboard** (Emergency Fund mini-card, Goals Summary, 30-day Upcoming panel, Budgets warning/over panel), **Add Transaction**, **History**, **Goals**, **Recurring**, **Budgets**, **Emergency Fund**, **Reports**, **Net Worth**, **Portfolio**, **Rebalance**, **Manage Stocks**, **Trades**, **Affordability**, **Rules**, and **Alerts**

### Complete
All planned wealth tracking, portfolio alerting, planning, budgeting, emergency fund, net worth history, and reporting modules are implemented.
