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
import { formatINR, resolveDatePreset } from "../utils/format.js";

const PRESETS = ["This week", "This month", "Last 30 days", "Custom"];

function ExpenseTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="card" style={{ padding: "0.5rem 0.75rem" }}>
      <div style={{ fontWeight: 600 }}>{label}</div>
      <div>{formatINR(row.rawTotal)}</div>
    </div>
  );
}

export default function DashboardPage() {
  const initialRange = resolveDatePreset("This month");
  const [preset, setPreset] = useState("This month");
  const [startDate, setStartDate] = useState(initialRange.startDate);
  const [endDate, setEndDate] = useState(initialRange.endDate);

  const [summary, setSummary] = useState(null);
  const [goals, setGoals] = useState([]);
  const [upcoming, setUpcoming] = useState(null);
  const [budgetStatuses, setBudgetStatuses] = useState([]);
  const [emergencyFund, setEmergencyFund] = useState(null);
  const [report, setReport] = useState(null);
  const [loadingSummary, setLoadingSummary] = useState(true);
  const [loadingReport, setLoadingReport] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function loadSummary() {
      setLoadingSummary(true);
      try {
        const [summaryData, goalsData, upcomingData, budgetsData, efData] = await Promise.all([
          api.getSummary(),
          api.getGoals(),
          api.getDashboardUpcoming(),
          api.getBudgetsStatus(),
          api.getEmergencyFund(),
        ]);
        if (!cancelled) {
          setSummary(summaryData);
          setGoals(goalsData);
          setUpcoming(upcomingData);
          setBudgetStatuses(budgetsData);
          setEmergencyFund(efData);
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoadingSummary(false);
      }
    }
    loadSummary();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function loadReport() {
      if (!startDate || !endDate) return;
      setLoadingReport(true);
      setError("");
      try {
        const data = await api.getPeriodReport(startDate, endDate);
        if (!cancelled) setReport(data);
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoadingReport(false);
      }
    }
    loadReport();
    return () => {
      cancelled = true;
    };
  }, [startDate, endDate]);

  function handlePresetChange(nextPreset) {
    setPreset(nextPreset);
    if (nextPreset !== "Custom") {
      const resolved = resolveDatePreset(nextPreset);
      setStartDate(resolved.startDate);
      setEndDate(resolved.endDate);
    }
  }

  const chartData = (report?.expense_by_category || []).map((item) => ({
    category: item.category_name,
    plotValue: Number(item.total),
    rawTotal: item.total,
  }));

  return (
    <div>
      <div className="section-header">
        <h2>Dashboard</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />

      {loadingSummary ? (
        <Spinner label="Loading bucket balances..." />
      ) : summary ? (
        <>
          <div className="metrics-grid">
            <div className="card">
              <div className="metric-label">Total Net Worth</div>
              <div className="metric-value">{formatINR(summary.total_net_worth)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Broker Cash</div>
              <div className="metric-value">{formatINR(summary.broker_cash)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Stock Holdings Value</div>
              <div className="metric-value">{formatINR(summary.holdings_value)}</div>
            </div>
            <div className="card">
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "0.4rem",
                }}
              >
                <span className="metric-label">Emergency Fund</span>
                {emergencyFund ? (
                  <span
                    className={`badge ${
                      emergencyFund.status === "Safe"
                        ? "badge-ok"
                        : emergencyFund.status === "Building"
                          ? "badge-near"
                          : emergencyFund.status === "Low"
                            ? "badge-danger"
                            : "badge-neutral"
                    }`}
                  >
                    {emergencyFund.status}
                  </span>
                ) : null}
              </div>
              <div className="metric-value">
                {emergencyFund?.has_enough_data
                  ? `${emergencyFund.months_covered} mo`
                  : "Not enough data"}
              </div>
              {emergencyFund ? (
                <div className="metric-sub">
                  {emergencyFund.has_enough_data
                    ? `${formatINR(emergencyFund.current_amount)} / ${formatINR(emergencyFund.target_amount)}`
                    : `Balance: ${formatINR(emergencyFund.current_amount)}`}
                </div>
              ) : null}
            </div>
          </div>

          {(() => {
            const activeGoals = goals
              .filter((g) => g.status === "active")
              .slice()
              .sort((a, b) => a.deadline.localeCompare(b.deadline) || a.priority - b.priority);
            const nearestGoal = activeGoals[0] || null;
            const behindCount = goals.filter((g) => g.tracking_status === "behind").length;
            const missedCount = goals.filter((g) => g.tracking_status === "missed").length;

            return (
              <div className="card">
                <div className="card-header">
                  <h3 className="card-title">Goals Summary</h3>
                  <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                    <span className={`badge ${behindCount > 0 ? "badge-near" : "badge-ok"}`}>
                      {behindCount} {behindCount === 1 ? "goal" : "goals"} behind
                    </span>
                    {missedCount > 0 ? (
                      <span className="badge badge-danger">{missedCount} missed</span>
                    ) : null}
                  </div>
                </div>
                {nearestGoal ? (
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      justifyContent: "space-between",
                      gap: "0.75rem",
                      alignItems: "center",
                    }}
                  >
                    <div>
                      <strong>{nearestGoal.name}</strong> ({nearestGoal.account_name}) — nearest
                      deadline <strong>{nearestGoal.deadline}</strong> ({nearestGoal.days_left} days
                      left)
                    </div>
                    <div style={{ color: "var(--text-muted)", fontSize: "0.9rem" }}>
                      {formatINR(nearestGoal.current_amount)} /{" "}
                      {formatINR(nearestGoal.target_amount)} ({nearestGoal.progress_pct}%)
                    </div>
                  </div>
                ) : (
                  <div style={{ color: "var(--text-muted)", fontSize: "0.92rem" }}>
                    {goals.length === 0
                      ? "No goals configured yet. Visit Goals to add a target."
                      : "No active upcoming goals."}
                  </div>
                )}
              </div>
            );
          })()}

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Upcoming (Next 30 Days)</h3>
              <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                <span className="badge badge-neutral">
                  {upcoming?.due_transfers_count || 0} recurring due
                </span>
                <span className="badge badge-neutral">
                  {upcoming?.goal_deadlines_count || 0} goal deadline(s)
                </span>
              </div>
            </div>
            {upcoming?.items?.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Type</th>
                      <th>Item</th>
                      <th>Details</th>
                      <th>Amount</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {upcoming.items.map((item, idx) => (
                      <tr key={`${item.kind}-${item.occurrence_id || item.goal_id}-${idx}`}>
                        <td>
                          <strong>{item.date}</strong>{" "}
                          <span style={{ color: "var(--text-muted)", fontSize: "0.82rem" }}>
                            ({item.days_until === 0 ? "today" : `in ${item.days_until}d`})
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              item.kind === "recurring_transfer" ? "badge-near" : "badge-ok"
                            }`}
                          >
                            {item.kind === "recurring_transfer" ? "Transfer" : "Goal"}
                          </span>
                        </td>
                        <td>
                          <strong>{item.title}</strong>
                        </td>
                        <td>{item.subtitle}</td>
                        <td>{formatINR(item.amount)}</td>
                        <td>{item.status.replace("_", " ")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div style={{ color: "var(--text-muted)", fontSize: "0.92rem" }}>
                No due recurring transfers or goal deadlines in the next 30 days.
              </div>
            )}
          </div>

          {(() => {
            const flaggedBudgets = budgetStatuses.filter(
              (b) => b.status === "WARNING" || b.status === "OVER"
            );
            const overCount = budgetStatuses.filter((b) => b.status === "OVER").length;
            const warnCount = budgetStatuses.filter((b) => b.status === "WARNING").length;

            return (
              <div className="card">
                <div className="card-header">
                  <h3 className="card-title">Budgets (This Month)</h3>
                  <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                    <span className={`badge ${overCount > 0 ? "badge-danger" : "badge-neutral"}`}>
                      {overCount} over
                    </span>
                    <span className={`badge ${warnCount > 0 ? "badge-near" : "badge-ok"}`}>
                      {warnCount} warning
                    </span>
                  </div>
                </div>
                {budgetStatuses.length === 0 ? (
                  <div style={{ color: "var(--text-muted)", fontSize: "0.92rem" }}>
                    No monthly category budgets set yet. Visit Budgets to configure limits.
                  </div>
                ) : flaggedBudgets.length === 0 ? (
                  <div style={{ color: "var(--text-muted)", fontSize: "0.92rem" }}>
                    All {budgetStatuses.length} active category budget(s) are under 80% used.
                  </div>
                ) : (
                  <div style={{ display: "grid", gap: "0.6rem" }}>
                    {flaggedBudgets.map((b) => (
                      <div
                        key={b.budget_id}
                        style={{
                          display: "flex",
                          flexWrap: "wrap",
                          justifyContent: "space-between",
                          gap: "0.5rem",
                          alignItems: "center",
                        }}
                      >
                        <div>
                          <strong>{b.category_name}</strong>{" "}
                          <span
                            className={`badge ${
                              b.status === "OVER" ? "badge-danger" : "badge-near"
                            }`}
                          >
                            {b.status} ({b.pct_used}%)
                          </span>
                        </div>
                        <div style={{ color: "var(--text-muted)", fontSize: "0.9rem" }}>
                          {formatINR(b.spent)} / {formatINR(b.monthly_limit)}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })()}

          <h3 style={{ marginBottom: "0.75rem" }}>Buckets</h3>
          {summary.accounts?.length ? (
            <div className="buckets-grid">
              {summary.accounts.map((acc) => (
                <div className="card" key={acc.id}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                    <strong>{acc.name}</strong>
                    <span className="badge badge-neutral">{acc.type.toUpperCase()}</span>
                  </div>
                  <div className="metric-sub">{acc.purpose}</div>
                  <div className="metric-value" style={{ marginTop: "0.55rem" }}>
                    {formatINR(acc.current_balance)}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState title="No buckets found" description="Accounts will appear once seeded." />
          )}
        </>
      ) : null}

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Income vs Expense</h3>
          <span style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
            {startDate} to {endDate}
          </span>
        </div>

        <div className="tabs">
          {PRESETS.map((p) => (
            <button
              key={p}
              type="button"
              className={`tab-btn ${preset === p ? "active" : ""}`}
              onClick={() => handlePresetChange(p)}
            >
              {p}
            </button>
          ))}
        </div>

        {preset === "Custom" ? (
          <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
            <div className="field">
              <label htmlFor="dash-start">Start Date</label>
              <input
                id="dash-start"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="dash-end">End Date</label>
              <input
                id="dash-end"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
            </div>
          </div>
        ) : null}

        {loadingReport ? (
          <Spinner label="Loading period report..." />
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
                <div className="metric-label">Net</div>
                <div className="metric-value">{formatINR(report.net)}</div>
              </div>
            </div>

            {chartData.length > 0 ? (
              <div style={{ width: "100%", height: 280 }}>
                <ResponsiveContainer>
                  <BarChart data={chartData} margin={{ top: 10, right: 16, left: 8, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                    <XAxis dataKey="category" stroke="var(--text-muted)" />
                    <YAxis stroke="var(--text-muted)" />
                    <Tooltip content={<ExpenseTooltip />} />
                    <Bar dataKey="plotValue" fill="var(--primary)" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <EmptyState
                title="No expenses in this period"
                description="Expenses recorded in the selected date range will appear by category."
              />
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
