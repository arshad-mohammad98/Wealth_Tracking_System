# Wealth_Tracking_System

A personal wealth tracking and portfolio management application built with a **Python FastAPI** backend (**SQLAlchemy** + **MySQL** via `pymysql`) and a **Streamlit** frontend.

> **Current Phases Implemented:**
> - **Phase 1:** Money tracker core (6 buckets, income/expense/transfer/cash-count ledger, atomic balance validation, period reports, history).
> - **Phase 2:** Portfolio manager with manual entry (stocks, manual prices, buy/sell trade ledger, broker cash vs. invested value, average-cost holdings & P/L, allocation drift, and affordability engine).
>
> See [docs/PLAN.md](docs/PLAN.md) for the full project plan and upcoming phases.

## Project Structure

```text
Wealth_Tracking_System/
├── backend/
│   ├── __init__.py
│   ├── database.py           # SQLAlchemy MySQL engine (pool_pre_ping), sessions, startup init
│   ├── main.py               # FastAPI app and Phase 1 + Phase 2 API endpoints
│   ├── models.py             # InnoDB/utf8mb4 ORM models: accounts, categories, transactions, stocks, stock_trades, settings
│   ├── portfolio_services.py # Broker cash, average-cost holdings, P/L, allocation, drift & affordability
│   ├── schemas.py            # Pydantic request/response schemas (Decimal money types)
│   ├── seed.py               # Initial accounts, categories, and default settings
│   └── services.py           # Bucket balance calculation, row-locked validation, and reporting
├── frontend/
│   ├── __init__.py
│   ├── api_client.py         # FastAPI HTTP client wrapper
│   ├── app.py                # Streamlit app shell and Phase 1 pages (Dashboard, Add Transaction, History)
│   ├── formatting.py         # Indian Rupee formatting (Rs 1,23,456.00)
│   └── portfolio_pages.py    # Phase 2 Streamlit pages (Portfolio, Manage Stocks, Trades, Affordability)
├── docs/
│   └── PLAN.md
├── tests/
│   ├── conftest.py
│   ├── test_frontend_helpers.py
│   ├── test_health.py
│   ├── test_money_tracker.py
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

## Application Setup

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

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and fill in your local MySQL credentials (never commit `.env`):
   ```bash
   cp .env.example .env
   ```

   Example `.env`:
   ```dotenv
   DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking
   TEST_DATABASE_URL=mysql+pymysql://USER:PASSWORD@localhost:3306/wealth_tracking_test
   TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
   TELEGRAM_CHAT_ID=your_telegram_chat_id_here
   ```

   > **Safety Note:** Automated tests strictly require `TEST_DATABASE_URL` with a database name ending in `_test` and refuse to run against `DATABASE_URL`.

## Running the Application

### 1. Start the FastAPI Backend

From the project root:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

On startup, SQLAlchemy creates any missing `InnoDB` (`utf8mb4`) tables and seeds default accounts, categories, and settings (`portfolio_budget = 3000.00`, `drift_threshold = 5.00`).

API endpoints:
- **Health & Buckets:** `GET /health`, `GET /accounts`, `GET /summary`, `GET /categories`
- **Money Tracker:** `POST /transactions`, `GET /transactions`, `DELETE /transactions/{id}`, `GET /report/period`
- **Portfolio & Stocks:** `GET/POST /stocks`, `PUT /stocks/{id}`, `PUT /stocks/{id}/price`, `POST /stock-trades`, `GET /stock-trades`, `DELETE /stock-trades/{id}`, `GET /portfolio`, `GET/PUT /settings`
- **Interactive API docs:** <http://127.0.0.1:8000/docs>

### 2. Start the Streamlit Frontend

In a separate terminal (with the virtual environment activated), run from the project root:

```bash
streamlit run frontend/app.py
```

Pages available in the sidebar navigation:
- **Dashboard** — bucket balances, broker cash vs. stock holdings value, total net worth, and income vs. expense by date range
- **Add Transaction** — Income, Expense, Transfer, and Cash Count adjustment forms
- **History** — filtered ledger table with delete actions
- **Portfolio** — holdings, average buy price, current price, P/L (Rs and %), target vs. actual allocation, and drift flags
- **Manage Stocks** — add/edit stocks, target % sum warnings, manual price updates, and portfolio budget / drift threshold settings
- **Trades** — Buy/Sell trade forms and trade history with delete
- **Affordability** — target amount per stock, shares possible, cost, leftover cash, and `NOT AFFORDABLE` indicators

## Running Tests

Ensure `TEST_DATABASE_URL` is configured in `.env` pointing to your dedicated `*_test` MySQL database, then run:

```bash
pytest -v
```
