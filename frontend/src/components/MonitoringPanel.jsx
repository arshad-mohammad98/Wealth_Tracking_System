import React, { useState } from "react";
import { api } from "../api.js";
import { Banner, Spinner } from "./Common.jsx";

export function MonitoringPanel({ status, loading, onUpdated }) {
  const [toggling, setToggling] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");

  async function handleToggle() {
    if (!status) return;
    setToggling(true);
    setError("");
    setFeedback("");
    try {
      await api.updateSettings({ monitoring_paused: !status.is_paused });
      setFeedback(status.is_paused ? "Monitoring resumed." : "Monitoring paused.");
      if (onUpdated) await onUpdated();
    } catch (err) {
      setError(err.message);
    } finally {
      setToggling(false);
    }
  }

  return (
    <div className="card" style={{ marginBottom: "1rem" }}>
      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={feedback} onDismiss={() => setFeedback("")} />
      {loading && !status ? (
        <Spinner label="Loading monitoring status..." />
      ) : status ? (
        <>
          <div className="monitoring-bar">
            <div>
              <div className="metric-label">Monitoring</div>
              <div style={{ marginTop: "0.25rem", display: "flex", gap: "0.5rem", alignItems: "center" }}>
                <span className={`badge ${status.is_paused ? "badge-near" : "badge-ok"}`}>
                  {status.is_paused ? "PAUSED" : "RUNNING"}
                </span>
                <span style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
                  Every {status.interval_minutes} min
                </span>
              </div>
            </div>
            <div>
              <div className="metric-label">Last Run (IST)</div>
              <div style={{ fontSize: "0.9rem", fontWeight: 500 }}>
                {status.last_run_at_ist || "Never"}
              </div>
              {status.last_message ? (
                <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                  {status.last_message}
                </div>
              ) : null}
            </div>
            <div>
              <div className="metric-label">Next Run (IST)</div>
              <div style={{ fontSize: "0.9rem", fontWeight: 500 }}>
                {status.next_run_at_ist || "-"}
              </div>
              <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Market: {status.market_hours_now ? "Open" : "Closed"}
              </div>
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button
                type="button"
                className="btn"
                onClick={handleToggle}
                disabled={toggling}
              >
                {toggling
                  ? "Updating..."
                  : status.is_paused
                    ? "Resume Monitoring"
                    : "Pause Monitoring"}
              </button>
            </div>
          </div>
          {status.market_hours_now && status.stale_stocks?.length > 0 ? (
            <div className="alert alert-warning" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
              Stale or missing prices during market hours:{" "}
              {status.stale_stocks.map((s) => s.symbol).join(", ")}
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
