# Wealth_Tracking_System

A personal wealth tracking application built with a **Python FastAPI** backend (SQLAlchemy + SQLite) and a **Streamlit** frontend.

> **Current Phase:** Phase 1 — Money Tracker Core (buckets, categories, income/expense/transfer/cash-count adjustment ledger, balance validation, period reports, and history). See [docs/PLAN.md](docs/PLAN.md) for the full project roadmap.

## Project Structure

```text
Wealth_Tracking_System/
├── backend/
│   ├── __init__.py
│   ├── database.py  # SQLAlchemy engine, session factory, startup init
│   ├── main.py      # FastAPI app and API endpoints
│   ├── models.py    # ORM models: accounts, categories, transactions
│   ├── schemas.py   # Pydantic request/response schemas
│   ├── seed.py      # Initial accounts and categories seed data
│   └── services.py  # Balance calculation, validation rules, and reporting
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

## Setup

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
   Copy `.env.example` to `.env` (defaults to `sqlite:///./wealth_tracking.db` if omitted):
   ```bash
   cp .env.example .env
   ```

## Running the Application

### 1. Start the FastAPI Backend

From the project root:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

On startup, SQLAlchemy creates the SQLite tables and seeds the default buckets (`Bank A`, `Bank B`, `Bank C`, `Broker Account`, `Cash Reserve`, `Petty Cash`) and categories if the tables are empty.

Useful endpoints:
- `GET /health` — returns `{"status": "ok"}`
- `GET /accounts` — active buckets with current balances
- `GET /summary` — all bucket balances and total net worth
- `GET /categories` — income and expense categories
- `POST /transactions` — record income, expense, transfer, or adjustment
- `GET /transactions` — list transactions (newest first) with filters (`start_date`, `end_date`, `account_id`, `type`, `category_id`)
- `DELETE /transactions/{id}` — delete a transaction
- `GET /report/period?start_date=&end_date=` — income, expense, net, and expense breakdown per category
- Interactive API docs: <http://127.0.0.1:8000/docs>

### 2. Start the Streamlit Frontend

In a separate terminal (with the virtual environment activated), run from the project root:

```bash
streamlit run frontend/app.py
```

By default, the frontend connects to `http://127.0.0.1:8000` (configurable via `BACKEND_URL` or the sidebar input).

## Running Tests

Run the full automated test suite (uses an isolated temporary SQLite database per test):

```bash
pytest -v
```
