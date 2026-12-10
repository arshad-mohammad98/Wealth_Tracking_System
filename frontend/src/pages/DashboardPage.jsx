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
  const [report, setReport] = useState(null);
  const [loadingSummary, setLoadingSummary] = useState(true);
  const [loadingReport, setLoadingReport] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function loadSummary() {
      setLoadingSummary(true);
      try {
        const [summaryData, goalsData] = await Promise.all([
          api.getSummary(),
          api.getGoals(),
        ]);
        if (!cancelled) {
          setSummary(summaryData);
          setGoals(goalsData);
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
