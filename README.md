# Wealth_Tracking_System

A personal wealth tracking and portfolio alerting application built with a **Python FastAPI** backend (**SQLAlchemy** + **MySQL** via `pymysql`), **APScheduler**, **yfinance**, and a **Streamlit** frontend.

> **Alert-Only Design:** This application never places, modifies, or cancels broker orders and never connects to any broker execution API. All stock alerts are informational notifications only.

> **Implemented Phases:**
> - **Phase 1:** Money tracker core (6 buckets, income/expense/transfer/cash-count ledger, atomic balance validation, period reports, history).
> - **Phase 2:** Portfolio manager (stocks, buy/sell trade ledger, broker cash vs. invested value, average-cost holdings & P/L, allocation drift, affordability).
> - **Phase 3:** Live prices via `yfinance`, fixed/trailing/profit-target stop-loss rules, IST market-hours APScheduler monitoring, price history charts, and Telegram alerts.
>
> See [docs/PLAN.md](docs/PLAN.md) for the full project roadmap.

## Project Structure

```text
Wealth_Tracking_System/
├── backend/
│   ├── services/
│   │   ├── __init__.py       # Re-exports ledger services
│   │   ├── ledger.py         # Bucket balance calculation, row-locked validation, reporting
│   │   ├── notify.py         # Telegram Bot API messaging and alerts_log persistence
│   │   ├── prices.py         # yfinance batch price fetching and bad-price confirmation checks
│   │   └── rules.py          # Pure stop-loss, trailing-stop, profit-target, and cooldown engine
│   ├── database.py           # SQLAlchemy MySQL engine (pool_pre_ping), startup init & schema checks
│   ├── main.py               # FastAPI app, APScheduler lifecycle, and REST endpoints
│   ├── models.py             # InnoDB/utf8mb4 ORM models
│   ├── portfolio_services.py # Broker cash, holdings, P/L, rules CRUD, allocation & affordability
│   ├── scheduler.py          # APScheduler job runner (Mon-Fri 09:15-15:30 Asia/Kolkata)
│   ├── schemas.py            # Pydantic request/response schemas (Decimal money types)
│   ├── seed.py               # Initial accounts, categories, and default settings
│   └── time_utils.py         # UTC storage and Asia/Kolkata (IST) display/market-hours helpers
├── frontend/
│   ├── api_client.py         # FastAPI HTTP client wrapper
│   ├── app.py                # Streamlit app shell and Phase 1 pages
│   ├── formatting.py         # Indian Rupee formatting (Rs 1,23,456.00)
│   └── portfolio_pages.py    # Portfolio, Manage Stocks, Trades, Affordability, Rules & Alerts pages
├── docs/
│   └── PLAN.md
├── tests/
│   ├── conftest.py
│   ├── test_frontend_helpers.py
│   ├── test_health.py
│   ├── test_money_tracker.py
│   ├── test_monitoring_and_alerts.py
│   └── test_portfolio.py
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

## Application & Telegram Setup

1. **Create and activate a virtual environment:**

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

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Create a Telegram Bot (optional, for push alerts):**
   - Message `@BotFather` on Telegram and run `/newbot` to obtain your `TELEGRAM_BOT_TOKEN`.
   - Start a chat with your bot and fetch your `TELEGRAM_CHAT_ID` (e.g., from `https://api.telegram.org/bot<TOKEN>/getUpdates` after sending a message to your bot).
   - If Telegram variables are omitted or left as placeholders, triggered alerts are still logged to `alerts_log` and visible in the **Alerts** page without crashing the scheduler.

4. **Configure `.env`:**
   Copy `.env.example` to `.env` and fill in your credentials (never commit `.env`):
   ```bash
   cp .env.example .env
   ```

   Keys in `.env`:
   ```dotenv
   DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking
   TEST_DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking_test
   TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
   TELEGRAM_CHAT_ID=your_telegram_chat_id_here
   ```

   > **Safety Note:** Automated tests strictly require `TEST_DATABASE_URL` with a database name ending in `_test` and refuse to run against `DATABASE_URL`.

## How Monitoring Works

- An **APScheduler** background job starts automatically with the FastAPI app and runs every `monitor_interval_minutes` (default `5` minutes).
- **Market Hours Gating:** Scheduled runs only execute **Monday–Friday between 09:15 and 15:30 `Asia/Kolkata` (IST)** when `monitoring_paused` is `false`.
- **Cycle Steps:**
  1. Batch-fetch latest prices via `yfinance` for active held or target stocks with `yahoo_symbol` configured (e.g., `RELIANCE.NS`).
  2. Reject prices `<= 0`; require a second confirming fetch before saving jumps greater than `30%`.
  3. Save valid prices to `stocks` (`current_price`, `price_updated_at`, `highest_price_since_buy`) and `price_history`.
  4. Evaluate fixed stop-loss, trailing stop, and profit-target rules (skipping zero holdings, inactive rules, stale prices `> 30 min` old during market hours, and cooldown windows).
  5. Send Telegram alerts (including `"Alert only. No order was placed."`) and record every attempt in `alerts_log`. If fetches fail for 3 consecutive cycles during market hours, a once-per-day `fetch_error`/`price_stale` alert is logged/sent.
- All timestamps are stored in **UTC** in MySQL and displayed in **IST**.

## Running the Application

### 1. Start the FastAPI Backend

From the project root:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

API endpoints:
- **Health & Buckets:** `GET /health`, `GET /accounts`, `GET /summary`, `GET /categories`
- **Money Tracker:** `POST /transactions`, `GET /transactions`, `DELETE /transactions/{id}`, `GET /report/period`
- **Portfolio & Trades:** `GET/POST /stocks`, `PUT /stocks/{id}`, `PUT /stocks/{id}/price`, `POST/GET /stock-trades`, `DELETE /stock-trades/{id}`, `GET /portfolio`, `GET/PUT /settings`
- **Live Prices, Rules & Alerts:** `GET/PUT /stocks/{id}/rule`, `POST /rules/{id}/reset`, `POST /prices/refresh`, `GET /prices/history`, `GET /alerts`, `POST /alerts/test`, `GET /monitoring/status`
- **Interactive API docs:** <http://127.0.0.1:8000/docs>

### 2. Start the Streamlit Frontend

In a separate terminal (with the virtual environment activated), run from the project root:

```bash
streamlit run frontend/app.py
```

Sidebar pages: **Dashboard**, **Add Transaction**, **History**, **Portfolio**, **Manage Stocks**, **Trades**, **Affordability**, **Rules**, and **Alerts**.

## Running Tests

Ensure `TEST_DATABASE_URL` is configured in `.env` pointing to your dedicated `*_test` MySQL database (tests mock `yfinance` and Telegram HTTP calls with zero external network access):

```bash
pytest -v
```
