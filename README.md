# Wealth_Tracking_System

A personal wealth tracking and portfolio alerting application built with a **Python FastAPI** backend (**SQLAlchemy** + **MySQL** via `pymysql`), **APScheduler**, **yfinance**, and a **React + Vite** frontend.

> **Alert-Only Design:** This application never places, modifies, or cancels broker orders and never connects to any broker execution API. All stock alerts are informational notifications only.

> **Implemented Features:**
> - **Phase 1:** Money tracker core (6 buckets, income/expense/transfer/cash-count ledger, atomic balance validation, period reports, history).
> - **Phase 2:** Portfolio manager (stocks, buy/sell trade ledger, broker cash vs. invested value, average-cost holdings & P/L, allocation drift, affordability).
> - **Phase 3:** Live prices via `yfinance`, fixed/trailing/profit-target stop-loss rules, IST market-hours APScheduler monitoring, price history charts, and Telegram alerts.
> - **Phase 4A (Part 1):** Goals with deadlines (per-bucket targets, 90-day pace & projected completion dates, `Ahead` / `On track` / `Behind` / `Missed` / `Completed` statuses, missed recovery suggestions, and daily `09:00 IST` Telegram deadline reminders).
> - **Phase 4A (Part 2):** Recurring transfer reminders (`monthly` day 1–28 / `weekly` schedules, idempotent 35-day occurrence generation, due & +2-day overdue Telegram reminders, user-confirmed Mark done with ledger validation, Skip, and 30-day Dashboard Upcoming panel).
> - **Phase 4B (Part 1):** Portfolio rebalancing suggestions (suggestions only, whole-share sells first, estimated charges & leftover cash, tax disclaimer notes), monthly expense category budgets (`WARNING >= 80%`, `OVER >= 100%` alerts once per level per month), and bucket low-balance alerts with 24-hour cooldown.
> - **Phase 4B (Part 2):** Emergency fund tracker (`Safe` / `Building` / `Low`, target months, counted buckets, lookback & manual override, Bank C goal creation), daily `net_worth_snapshots`, unified monthly reports with MoM comparisons, and CSV / 4-sheet Excel (`openpyxl`) exports.
> - **Frontend:** React + Vite SPA (`react-router-dom`, `recharts`) with dark/light mode, responsive sidebar, exact `Intl.NumberFormat("en-IN")` currency formatting, and offline health detection.
>
> See [docs/PLAN.md](docs/PLAN.md) for the full project roadmap.

## Project Structure

```text
Wealth_Tracking_System/
├── backend/
│   ├── services/
│   │   ├── __init__.py       # Re-exports ledger services
│   │   ├── budgets.py        # Monthly expense budgets, status bars, and low-balance 24h alerts
│   │   ├── emergency.py      # Emergency fund coverage, lookback/override settings & goal linking
│   │   ├── goals.py          # Goal pace math, status transitions, CRUD, and daily reminders
│   │   ├── ledger.py         # Bucket balance calculation, row-locked validation, reporting
│   │   ├── notify.py         # Telegram Bot API messaging and alerts_log persistence
│   │   ├── prices.py         # yfinance batch price fetching and bad-price confirmation checks
│   │   ├── rebalance.py      # Pure SELL-first, cash-capped BUY/SELL/HOLD suggestion engine
│   │   ├── recurring.py      # Recurring schedules, 35-day occurrences, confirmations & upcoming feed
│   │   ├── reports.py        # Net worth snapshots, monthly reports, CSV & Excel (openpyxl) exports
│   │   └── rules.py          # Pure stop-loss, trailing-stop, profit-target, and cooldown engine
│   ├── database.py           # SQLAlchemy MySQL engine (pool_pre_ping), startup init & schema checks
│   ├── main.py               # FastAPI app, CORS, APScheduler lifecycle, and REST endpoints
│   ├── models.py             # InnoDB/utf8mb4 ORM models
│   ├── portfolio_services.py # Broker cash, holdings, P/L, rules CRUD, allocation & affordability
│   ├── scheduler.py          # APScheduler market-hours monitoring & daily 09:00 IST jobs
│   ├── schemas.py            # Pydantic request/response schemas (Decimal money types)
│   ├── seed.py               # Initial accounts, categories, and default settings
│   └── time_utils.py         # UTC storage and Asia/Kolkata (IST) display/market-hours helpers
├── frontend/
│   ├── src/
│   │   ├── components/       # Shared UI components (Spinner, ConfirmDialog, MonitoringPanel)
│   │   ├── pages/            # Dashboard, AddTransaction, History, Goals, Recurring, Budgets, EmergencyFund, Reports, NetWorth, Portfolio, Rebalance, ManageStocks, Trades, Affordability, Rules, Alerts
│   │   ├── utils/            # Indian money formatting (formatINR) & validation + Vitest unit tests
│   │   ├── api.js            # Fetch wrapper with timeout and backend error extraction
│   │   ├── App.jsx           # Router, sidebar navigation, theme toggle, /health offline banner
│   │   ├── main.jsx
│   │   └── styles.css
│   ├── .env.example          # VITE_API_URL placeholder
│   ├── index.html
│   ├── package.json
│   └── vite.config.js
├── docs/
│   └── PLAN.md
├── tests/
│   ├── conftest.py
│   ├── test_emergency_reports_snapshots.py
│   ├── test_goals.py
│   ├── test_health.py
│   ├── test_money_tracker.py
│   ├── test_monitoring_and_alerts.py
│   ├── test_portfolio.py
│   ├── test_rebalance_and_budgets.py
│   └── test_recurring.py
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

## MySQL Setup

1. **Ensure MySQL 8.x is running locally** on port `3306` (e.g., Windows service `MYSQL80`).

2. **Create the application database and dedicated test database** in MySQL:

   ```sql
   CREATE DATABASE IF NOT EXISTS wealth_tracking
     CHARACTER SET utf8mb4
     COLLATE utf8mb4_unicode_ci;

   CREATE DATABASE IF NOT EXISTS wealth_tracking_test
     CHARACTER SET utf8mb4
     COLLATE utf8mb4_unicode_ci;
   ```

   Optionally create a dedicated MySQL user with privileges on both databases:

   ```sql
   CREATE USER 'wealth_user'@'localhost' IDENTIFIED BY 'YOUR_STRONG_PASSWORD';
   GRANT ALL PRIVILEGES ON wealth_tracking.* TO 'wealth_user'@'localhost';
   GRANT ALL PRIVILEGES ON wealth_tracking_test.* TO 'wealth_user'@'localhost';
   FLUSH PRIVILEGES;
   ```

## Backend Setup & Telegram Alerts

1. **Create and activate a Python virtual environment:**

   On Windows (PowerShell):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   On macOS / Linux:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Create a Telegram Bot (optional, for push alerts):**
   - Message `@BotFather` on Telegram and run `/newbot` to obtain your `TELEGRAM_BOT_TOKEN`.
   - Start a chat with your bot and fetch your `TELEGRAM_CHAT_ID` (e.g., from `https://api.telegram.org/bot<TOKEN>/getUpdates` after sending a message to your bot).
   - If Telegram variables are omitted or left as placeholders, triggered alerts are still logged to `alerts_log` and visible on the **Alerts** page without crashing the scheduler.

4. **Configure root `.env`:**
   Copy `.env.example` to `.env` and fill in your credentials (never commit `.env`):
   ```bash
   cp .env.example .env
   ```

   Keys in `.env`:
   ```dotenv
   DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking
   TEST_DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking_test
   CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
   TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
   TELEGRAM_CHAT_ID=your_telegram_chat_id_here
   ```

   > **Safety Note:** Automated backend tests strictly require `TEST_DATABASE_URL` with a database name ending in `_test` and refuse to run against `DATABASE_URL`.

## How Monitoring & Daily Goal Reminders Work

- **Stock Price Monitoring:** An **APScheduler** job starts automatically with the FastAPI app and runs every `monitor_interval_minutes` (default `5` minutes) **Monday–Friday between 09:15 and 15:30 `Asia/Kolkata` (IST)** when `monitoring_paused` is `false`.
  1. Batch-fetch latest prices via `yfinance` for active held or target stocks with `yahoo_symbol` configured (e.g., `RELIANCE.NS`).
  2. Reject prices `<= 0`; require a second confirming fetch before saving jumps greater than `30%`.
  3. Save valid prices to `stocks` (`current_price`, `price_updated_at`, `highest_price_since_buy`) and `price_history`.
  4. Evaluate fixed stop-loss, trailing stop, and profit-target rules (skipping zero holdings, inactive rules, stale prices `> 30 min` old during market hours, and cooldown windows).
  5. Send Telegram alerts (including `"Alert only. No order was placed."`) and record every attempt in `alerts_log`. If fetches fail for 3 consecutive cycles during market hours, a once-per-day `fetch_error`/`price_stale` alert is logged/sent.
- **Daily Checks, Budgets, Net Worth & Alerts (`09:00 Asia/Kolkata`):**
  - Goals (`d30`, `d7`, `d0`, `missed`) and recurring transfer occurrences (35-day generation, due + 2-day overdue reminders) are evaluated daily at `09:00 IST` (and via `POST /jobs/daily/run`), which also captures today's idempotent `net_worth_snapshots` row (`POST /snapshots/run` also captures it on demand).
  - Monthly expense category budgets (`WARNING >= 80%`, `OVER >= 100%`) and bucket minimum balance thresholds (`< min_balance`, 24-hour `last_alerted_at` cooldown) are evaluated whenever an expense transaction is saved (`POST /transactions`) and in the daily `09:00 IST` job. Budget alerts respect the `budget_alerts_enabled` toggle, and all Telegram failures are logged without crashing requests or the scheduler.
- All timestamps are stored in **UTC** in MySQL and displayed in **IST**.

## Running the Application

### 1. Start the FastAPI Backend (Port `8000`)

From the project root:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

- API root: <http://127.0.0.1:8000>
- Interactive API docs: <http://127.0.0.1:8000/docs>

### 2. Start the React Frontend (Port `5173`)

In a separate terminal, from `frontend/`:

```bash
cd frontend
npm install
npm run dev
```

Optional: copy `frontend/.env.example` to `frontend/.env` to override `VITE_API_URL` (defaults to `http://127.0.0.1:8000`).

- Frontend URL: <http://localhost:5173> or <http://127.0.0.1:5173>

Pages available in the sidebar: **Dashboard**, **Add Transaction**, **History**, **Goals**, **Recurring**, **Budgets**, **Emergency Fund**, **Reports**, **Net Worth**, **Portfolio**, **Rebalance**, **Manage Stocks**, **Trades**, **Affordability**, **Rules**, and **Alerts**.

## Running Tests

### Backend Tests (`pytest`)
Ensure `TEST_DATABASE_URL` is configured in `.env` pointing to your dedicated `*_test` MySQL database (external `yfinance` and Telegram calls are mocked):

```bash
pytest -v
```

### Frontend Unit Tests (`Vitest`) and Production Build
From `frontend/`:

```bash
npm test
npm run build
```
