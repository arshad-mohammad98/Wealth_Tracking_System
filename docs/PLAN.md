# Wealth_Tracking_System — Project Plan

## Overview

`Wealth_Tracking_System` is a personal wealth management system built with FastAPI, SQLAlchemy, MySQL, and Streamlit to organize cash and investment accounts into dedicated buckets, manage a target stock portfolio allocation with manual prices and trade tracking, and monitor net worth without double counting.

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

| Holding | Risk Profile | Target Allocation | Target Amount (Rs 3,000 base) |
| :--- | :--- | :---: | :---: |
| Stock 1 | Safe | 40% | Rs 1,200 |
| Stock 2 | Moderate | 25% | Rs 750 |
| Stock 3 | Moderate | 25% | Rs 750 |
| Stock 4 | High risk | 10% | Rs 300 |
| **Total** | | **100%** | **Rs 3,000** |

---

## Implementation Phases

### Phase 1 — Money Tracker Core (Implemented)
- MySQL (`InnoDB`, `utf8mb4`) persistence for `accounts`, `categories`, and `transactions` (with `direction` for cash-count adjustments)
- Atomic balance validation and concurrent overspend protection (`SELECT ... FOR UPDATE`)
- Income/expense/transfer/cash-count ledger, period income vs. expense reports, and transaction history with filters and safe delete
- Streamlit Dashboard, Add Transaction, and History pages with Indian Rupee formatting (`Rs 1,23,456.00`)

### Phase 2 — Portfolio Manager with Manual Entry (Implemented)
- `stocks`, `stock_trades`, and `settings` tables in MySQL
- Separate **Broker cash** vs. **Invested value** tracking and double-count-free net worth in `/summary`
- Average-cost holding valuation, unrealized P/L (Rs and %), and realized P/L (accounting for buy/sell charges)
- Allocation engine with editable portfolio budget, target allocation warnings, drift threshold detection, and share affordability (`NOT AFFORDABLE` detection)
- Streamlit **Portfolio**, **Manage Stocks**, **Trades**, and **Affordability** pages

### Upcoming Phases (Not Yet Implemented)
- **Live Prices:** Automated market price feeds
- **Stop-Loss Rules:** Downside threshold monitoring on portfolio holdings
- **Rebalancing Suggestions:** Buy/sell action recommendations based on drift
- **Goals with Deadlines:** Target savings and investment goal tracking
- **Recurring Transfers & Alerts:** Automated schedules (`apscheduler`) and Telegram notifications
