import React, { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR } from "../utils/format.js";

function getLocalMonthYYYYMM() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  return `${y}-${m}`;
}

function MoneyTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="card" style={{ padding: "0.5rem 0.75rem" }}>
      <div style={{ fontWeight: 600 }}>{label}</div>
      <div>{formatINR(row.rawTotal)}</div>
    </div>
  );
}

export default function ReportsPage() {
  const [month, setMonth] = useState(getLocalMonthYYYYMM);
  const [report, setReport] = useState(null);
  const [accounts, setAccounts] = useState([]);
  const [exportAccountId, setExportAccountId] = useState("");
  const [loading, setLoading] = useState(true);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [exportingXlsx, setExportingXlsx] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  async function loadReport(targetMonth = month) {
    setLoading(true);
    setError("");
    try {
      const [repData, accRows] = await Promise.all([
        api.getMonthlyReport(targetMonth),
        api.getAccounts(),
      ]);
      setReport(repData);
      setAccounts(accRows);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadReport(month);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [month]);

  async function handleExportCsv() {
    if (!report) return;
    setError("");
    setSuccess("");
    setExportingCsv(true);
    try {
      const filename = await api.downloadTransactionsCsv({
        start_date: report.start_date,
        end_date: report.end_date,
        account_id: exportAccountId || undefined,
      });
      setSuccess(`Exported ${filename}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setExportingCsv(false);
    }
  }

  async function handleExportXlsx() {
    setError("");
    setSuccess("");
    setExportingXlsx(true);
    try {
      const filename = await api.downloadMonthlyXlsx(month);
      setSuccess(`Exported ${filename}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setExportingXlsx(false);
    }
  }

  const incomeVsExpenseData = report
    ? [
        {
          label: "Income",
          plotValue: Number(report.total_income),
          rawTotal: report.total_income,
        },
        {
          label: "Expense",
          plotValue: Number(report.total_expense),
          rawTotal: report.total_expense,
        },
        {
          label: "Net Saving",
          plotValue: Number(report.net_saving),
          rawTotal: report.net_saving,
        },
      ]
    : [];

  const categoryChartData = (report?.expense_by_category || []).map((item) => ({
    category: item.category_name,
    plotValue: Number(item.total),
    rawTotal: item.total,
  }));

  return (
    <div>
      <div className="section-header">
        <h2>Monthly Reports &amp; Exports</h2>
        <div style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap", alignItems: "center" }}>
          <label htmlFor="report-month" style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
            Month:
          </label>
          <input
            id="report-month"
            type="month"
            value={month}
            onChange={(e) => setMonth(e.target.value)}
          />
          <select
            aria-label="CSV Account Filter"
            value={exportAccountId}
            onChange={(e) => setExportAccountId(e.target.value)}
          >
            <option value="">All Accounts (CSV)</option>
            {accounts.map((acc) => (
              <option key={acc.id} value={acc.id}>
                {acc.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            disabled={loading || exportingCsv}
            onClick={handleExportCsv}
          >
            {exportingCsv ? "Exporting CSV..." : "Export CSV"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={loading || exportingXlsx}
            onClick={handleExportXlsx}
          >
            {exportingXlsx ? "Exporting Excel..." : "Export Excel"}
          </button>
        </div>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      {loading ? (
        <Spinner label="Building monthly report..." />
      ) : report ? (
        <>
          <div className="metrics-grid">
            <div className="card">
              <div className="metric-label">Total Income</div>
              <div className="metric-value profit-text">{formatINR(report.total_income)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Total Expense</div>
              <div className="metric-value loss-text">{formatINR(report.total_expense)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Net Saving</div>
              <div className="metric-value">{formatINR(report.net_saving)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Savings Rate</div>
              <div className="metric-value">{report.savings_rate_pct}%</div>
              {report.savings_rate_note ? (
                <div className="metric-sub">{report.savings_rate_note}</div>
              ) : null}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">
                Month-over-Month Comparison (vs {report.comparison.previous_month})
              </h3>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>{report.month}</th>
                    <th>{report.comparison.previous_month}</th>
                    <th>Change (Rs)</th>
                    <th>Change (%)</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ["Income", report.comparison.income],
                    ["Expense", report.comparison.expense],
                    ["Net Saving", report.comparison.net_saving],
                  ].map(([label, metric]) => (
                    <tr key={label}>
                      <td><strong>{label}</strong></td>
                      <td>{formatINR(metric.current)}</td>
                      <td>{formatINR(metric.previous)}</td>
                      <td>{formatINR(metric.change_rs)}</td>
                      <td>{metric.change_pct !== null ? `${metric.change_pct}%` : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="goals-grid" style={{ marginBottom: "1rem" }}>
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <h3 className="card-title">Income vs Expense vs Net Saving</h3>
              </div>
              <div style={{ width: "100%", height: 260 }}>
                <ResponsiveContainer>
                  <BarChart data={incomeVsExpenseData} margin={{ top: 10, right: 12, left: 8, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                    <XAxis dataKey="label" stroke="var(--text-muted)" />
                    <YAxis stroke="var(--text-muted)" />
                    <Tooltip content={<MoneyTooltip />} />
                    <Bar dataKey="plotValue" fill="var(--primary)" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <h3 className="card-title">Expense by Category</h3>
              </div>
              {categoryChartData.length === 0 ? (
                <EmptyState
                  title="No expenses this month"
                  description="Expense categories for this month will appear here."
                />
              ) : (
                <div style={{ width: "100%", height: 260 }}>
                  <ResponsiveContainer>
                    <BarChart data={categoryChartData} margin={{ top: 10, right: 12, left: 8, bottom: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="category" stroke="var(--text-muted)" />
                      <YAxis stroke="var(--text-muted)" />
                      <Tooltip content={<MoneyTooltip />} />
                      <Bar dataKey="plotValue" fill="var(--danger)" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Top 5 Expenses</h3>
            </div>
            {report.top_expenses.length === 0 ? (
              <EmptyState
                title="No expenses recorded"
                description="Top individual expenses in the selected month will be listed here."
              />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Category</th>
                      <th>Bucket</th>
                      <th>Amount</th>
                      <th>Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.top_expenses.map((tx) => (
                      <tr key={tx.transaction_id}>
                        <td>{tx.date}</td>
                        <td>{tx.category_name}</td>
                        <td>{tx.account_name}</td>
                        <td className="loss-text">{formatINR(tx.amount)}</td>
                        <td className="wrap-cell">{tx.note || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="goals-grid">
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <h3 className="card-title">Portfolio &amp; Net Worth Summary</h3>
              </div>
              <div style={{ display: "grid", gap: "0.4rem", fontSize: "0.92rem" }}>
                <div>
                  Invested Value: <strong>{formatINR(report.portfolio.current_invested)}</strong>
                </div>
                <div>
                  Holdings Value:{" "}
                  <strong>{formatINR(report.portfolio.current_holdings_value)}</strong>
                </div>
                <div>
                  Unrealized P/L:{" "}
                  <strong
                    className={
                      Number(report.portfolio.unrealized_pl) >= 0 ? "profit-text" : "loss-text"
                    }
                  >
                    {formatINR(report.portfolio.unrealized_pl)} (
                    {report.portfolio.unrealized_pl_pct}%)
                  </strong>
                </div>
                <div>
                  Realized P/L ({report.month}):{" "}
                  <strong>{formatINR(report.portfolio.realized_pl_in_month)}</strong>
                </div>
                <div>
                  Net Worth Snapshot Span:{" "}
                  {report.net_worth ? (
                    <strong>
                      {formatINR(report.net_worth.start_total)} ({report.net_worth.start_date}) →{" "}
                      {formatINR(report.net_worth.end_total)} ({report.net_worth.end_date}) [
                      {formatINR(report.net_worth.change_rs)}]
                    </strong>
                  ) : (
                    <span style={{ color: "var(--text-muted)" }}>
                      No snapshots recorded for {report.month}.
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <h3 className="card-title">Budgets &amp; Goals Overview</h3>
              </div>
              {report.budgets.length === 0 && report.goals.length === 0 ? (
                <div style={{ color: "var(--text-muted)", fontSize: "0.9rem" }}>
                  No category budgets or goals configured.
                </div>
              ) : (
                <div style={{ display: "grid", gap: "0.5rem", fontSize: "0.9rem" }}>
                  {report.budgets.map((b) => (
                    <div key={b.budget_id} style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>
                        Budget <strong>{b.category_name}</strong> ({b.status})
                      </span>
                      <span>
                        {formatINR(b.spent)} / {formatINR(b.monthly_limit)}
                      </span>
                    </div>
                  ))}
                  {report.goals.map((g) => (
                    <div key={g.id} style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>
                        Goal <strong>{g.name}</strong> ({g.tracking_status.replace("_", " ")})
                      </span>
                      <span>
                        {formatINR(g.current_amount)} / {formatINR(g.target_amount)} ({g.progress_pct}%)
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </>
      ) : null}
    </div>
  );
}
