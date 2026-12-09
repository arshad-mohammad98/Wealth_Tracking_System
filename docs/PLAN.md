# Wealth_Tracking_System — Project Plan

## Overview

`Wealth_Tracking_System` is a personal wealth management system designed to organize cash and investment accounts into dedicated buckets, manage a target stock portfolio allocation, track cash flows, and generate actionable reports.

---

## Buckets

Funds are separated into six distinct buckets by purpose:

1. **Bank A** — Broker funding only
2. **Bank B** — Daily expenses
3. **Bank C** — Emergency fund
4. **Broker account** — Investment and trading account
5. **Cash Reserve** — Physical backup cash
6. **Petty Cash** — Everyday cash

---

## Portfolio

Target initial allocation of **Rs 3,000** across four stocks by risk tier:

| Holding | Risk Profile | Target Allocation | Target Amount |
| :--- | :--- | :---: | :---: |
| Stock 1 | Safe | 40% | Rs 1,200 |
| Stock 2 | Moderate | 25% | Rs 750 |
| Stock 3 | Moderate | 25% | Rs 750 |
| Stock 4 | High risk | 10% | Rs 300 |
| **Total** | | **100%** | **Rs 3,000** |

---

## Planned Features

- **Income & Expense Tracking:** Record inflows and outflows with transaction dates and bucket assignments.
- **Transfers Between Buckets:** Move funds across bank, broker, and cash buckets while keeping balances consistent.
- **Manual Cash Counts with Adjustment Entries:** Reconcile physical cash (*Cash Reserve* and *Petty Cash*) against recorded balances using explicit adjustment entries.
- **Stop-Loss Rules:** Define and monitor downside thresholds on portfolio holdings.
- **Rebalancing Suggestions:** Compare current holdings against target percentages (40% / 25% / 25% / 10%) and suggest buy/sell adjustments.
- **Goals with Deadlines:** Track savings or investment targets alongside target completion dates.
- **Recurring Transfers:** Automate or schedule periodic bucket-to-bucket transfer workflows.
- **Reports:** Generate periodic summaries of bucket balances, cash flows, and portfolio performance.

---

## Current Milestone

- Base project scaffold (`backend/`, `frontend/`, `docs/`, `tests/`)
- FastAPI `/health` endpoint returning `{"status": "ok"}`
- Streamlit page calling `/health` and displaying the result
