import React, { useEffect, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR } from "../utils/format.js";

function NetWorthTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="card" style={{ padding: "0.55rem 0.8rem", fontSize: "0.86rem" }}>
      <div style={{ fontWeight: 700, marginBottom: "0.25rem" }}>{label}</div>
      <div>Total: <strong>{formatINR(row.total)}</strong></div>
      <div>Banks: {formatINR(row.bank_total)}</div>
      <div>Cash: {formatINR(row.cash_total)}</div>
      <div>Broker Cash: {formatINR(row.broker_cash)}</div>
      <div>Holdings: {formatINR(row.holdings_value)}</div>
    </div>
  );
}

export default function NetWorthPage() {
  const [snapshots, setSnapshots] = useState([]);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [capturing, setCapturing] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  async function loadSnapshots() {
    setLoading(true);
    setError("");
    try {
      const rows = await api.getNetWorthHistory({
        start_date: startDate || undefined,
        end_date: endDate || undefined,
      });
      setSnapshots(rows);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadSnapshots();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startDate, endDate]);

  async function handleTakeSnapshot() {
    setCapturing(true);
    setError("");
    setSuccess("");
    try {
      const snap = await api.runNetWorthSnapshot();
      setSuccess(
        `Saved net worth snapshot for ${snap.snapshot_date}: ${formatINR(snap.total)}.`
      );
      await loadSnapshots();
    } catch (err) {
      setError(err.message);
    } finally {
      setCapturing(false);
    }
  }

  const firstDate = snapshots.length > 0 ? snapshots[0].snapshot_date : null;
  const chartData = snapshots.map((s) => ({
    ...s,
    plotTotal: Number(s.total),
  }));

  return (
    <div>
      <div className="section-header">
        <h2>Net Worth History</h2>
        <button
          type="button"
          className="btn btn-primary"
          disabled={capturing}
          onClick={handleTakeSnapshot}
        >
          {capturing ? "Saving Snapshot..." : "Take Snapshot Now"}
        </button>
      </div>

      <Banner
        kind="info"
        message={
          firstDate
            ? `Net worth history begins on your first recorded snapshot (${firstDate}). Daily snapshots are saved automatically at 09:00 IST or via Take Snapshot Now; older days before your first snapshot cannot be rebuilt exactly.`
            : "Net worth history starts from the first saved snapshot (recorded daily at 09:00 IST or via Take Snapshot Now). Older days before your first snapshot cannot be rebuilt exactly."
        }
      />

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="card">
        <div className="form-grid" style={{ alignItems: "end" }}>
          <div className="field">
            <label htmlFor="nw-start">Start Date</label>
            <input
              id="nw-start"
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="nw-end">End Date</label>
            <input
              id="nw-end"
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
            />
          </div>
          <div>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setStartDate("");
                setEndDate("");
              }}
            >
              Clear Dates
            </button>
          </div>
        </div>
      </div>

      {loading ? (
        <Spinner label="Loading net worth history..." />
      ) : snapshots.length === 0 ? (
        <EmptyState
          title="No net worth snapshots yet"
          description="Click 'Take Snapshot Now' to capture today's net worth breakdown and start your timeline."
        />
      ) : (
        <>
          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Total Net Worth Over Time</h3>
            </div>
            <div style={{ width: "100%", height: 300 }}>
              <ResponsiveContainer>
                <LineChart data={chartData} margin={{ top: 10, right: 16, left: 8, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="snapshot_date" stroke="var(--text-muted)" />
                  <YAxis stroke="var(--text-muted)" />
                  <Tooltip content={<NetWorthTooltip />} />
                  <Line
                    type="monotone"
                    dataKey="plotTotal"
                    stroke="var(--primary)"
                    strokeWidth={2.5}
                    dot={{ r: 3 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Daily Snapshots ({snapshots.length})</h3>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Bank Total</th>
                    <th>Cash Total</th>
                    <th>Broker Cash</th>
                    <th>Holdings Value</th>
                    <th>Total Net Worth</th>
                    <th>Recorded At</th>
                  </tr>
                </thead>
                <tbody>
                  {snapshots
                    .slice()
                    .reverse()
                    .map((s) => (
                      <tr key={s.id}>
                        <td><strong>{s.snapshot_date}</strong></td>
                        <td>{formatINR(s.bank_total)}</td>
                        <td>{formatINR(s.cash_total)}</td>
                        <td>{formatINR(s.broker_cash)}</td>
                        <td>{formatINR(s.holdings_value)}</td>
                        <td><strong>{formatINR(s.total)}</strong></td>
                        <td>{s.created_at_ist}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
