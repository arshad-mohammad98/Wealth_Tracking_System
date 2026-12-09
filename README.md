# Wealth_Tracking_System

A personal wealth tracking application built with a **Python FastAPI** backend (**SQLAlchemy** + **MySQL** via `pymysql`) and a **Streamlit** frontend.

> **Current Phase:** Phase 1 — Money Tracker Core (buckets, categories, income/expense/transfer/cash-count adjustment ledger, atomic balance validation, period reports, and history). See [docs/PLAN.md](docs/PLAN.md) for the full project roadmap.

## Project Structure

```text
Wealth_Tracking_System/
├── backend/
│   ├── __init__.py
│   ├── database.py  # SQLAlchemy MySQL engine (pool_pre_ping), sessions, startup init
│   ├── main.py      # FastAPI app and API endpoints
│   ├── models.py    # InnoDB/utf8mb4 ORM models: accounts, categories, transactions
│   ├── schemas.py   # Pydantic request/response schemas (Decimal money types)
│   ├── seed.py      # Initial accounts and categories seed data
│   └── services.py  # Balance calculation, row-locked validation, and reporting
├── frontend/
│   ├── __init__.py
│   ├── api_client.py # FastAPI HTTP client wrapper
│   ├── app.py        # Streamlit UI (Dashboard, Add Transaction, History)
│   └── formatting.py # Indian Rupee formatting (Rs 1,23,456.00)
├── docs/
│   └── PLAN.md
├── tests/
│   ├── conftest.py
│   ├── test_frontend_helpers.py
│   ├── test_health.py
│   └── test_money_tracker.py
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

   Optionally create a dedicated MySQL user with privileges on both databases (or use your existing local MySQL user):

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

On startup, SQLAlchemy creates the `InnoDB` (`utf8mb4`) tables if missing and seeds the 6 default buckets (`Bank A`, `Bank B`, `Bank C`, `Broker Account`, `Cash Reserve`, `Petty Cash`) and default categories when empty.

Useful endpoints:
- `GET /health` — verifies DB connection (`{"status": "ok", "database": "connected"}`)
- `GET /accounts` — active buckets with current balances
- `GET /summary` — all bucket balances and total net worth
- `GET /categories` — income and expense categories
- `POST /transactions` — record income, expense, transfer, or adjustment
- `GET /transactions` — list transactions (newest first) with filters (`start_date`, `end_date`, `account_id`, `type`, `category_id`)
- `DELETE /transactions/{id}` — delete a transaction (rejected if any balance would become negative)
- `GET /report/period?start_date=&end_date=` — income, expense, net, and expense breakdown per category
- Interactive API docs: <http://127.0.0.1:8000/docs>

### 2. Start the Streamlit Frontend

In a separate terminal (with the virtual environment activated), run from the project root:

```bash
streamlit run frontend/app.py
```

By default, the frontend connects to `http://127.0.0.1:8000` (configurable via `BACKEND_URL` or the sidebar input).

## Running Tests

Ensure `TEST_DATABASE_URL` is configured in `.env` pointing to your dedicated `*_test` MySQL database, then run:

```bash
pytest -v
```
