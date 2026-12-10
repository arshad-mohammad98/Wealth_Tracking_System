import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { MonitoringPanel } from "../components/MonitoringPanel.jsx";
import { formatINR, formatPct } from "../utils/format.js";

const RULE_TYPES = ["stop_loss", "trailing", "profit_target", "price_stale", "fetch_error"];

export default function AlertsPage() {
  const [stocks, setStocks] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [monStatus, setMonStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [sendingTest, setSendingTest] = useState(false);
  const [error, setError] = useState("");
  const [testFeedback, setTestFeedback] = useState(null);

  const [stockId, setStockId] = useState("");
  const [ruleType, setRuleType] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [stockRows, alertRows, mData] = await Promise.all([
        api.getStocks(),
        api.listAlerts({
          stock_id: stockId,
          rule_type: ruleType,
          start_date: startDate,
          end_date: endDate,
        }),
        api.getMonitoringStatus(),
      ]);
      setStocks(stockRows);
      setAlerts(alertRows);
      setMonStatus(mData);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stockId, ruleType, startDate, endDate]);

  async function handleSendTestAlert() {
    setSendingTest(true);
    setError("");
    setTestFeedback(null);
    try {
      const res = await api.sendTestAlert();
      setTestFeedback({
        kind: res.sent_ok ? "success" : "warning",
        message: res.detail,
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setSendingTest(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <h2>Alerts Log</h2>
        <button
          type="button"
          className="btn btn-primary"
          onClick={handleSendTestAlert}
          disabled={sendingTest}
        >
          {sendingTest ? "Sending..." : "Send Test Alert"}
        </button>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      {testFeedback ? (
        <Banner
          kind={testFeedback.kind}
          message={testFeedback.message}
          onDismiss={() => setTestFeedback(null)}
        />
      ) : null}

      <MonitoringPanel status={monStatus} loading={loading} onUpdated={loadAll} />

      <div className="card" style={{ marginBottom: "1rem" }}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="al-stock">Stock</label>
            <select
              id="al-stock"
              value={stockId}
              onChange={(e) => setStockId(e.target.value)}
            >
              <option value="">All Stocks</option>
              {stocks.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.symbol} — {s.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="al-type">Rule Type</label>
            <select
              id="al-type"
              value={ruleType}
              onChange={(e) => setRuleType(e.target.value)}
            >
              <option value="">All Rule Types</option>
              {RULE_TYPES.map((rt) => (
                <option key={rt} value={rt}>
                  {rt}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="al-start">Start Date</label>
            <input
              id="al-start"
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="al-end">End Date</label>
            <input
              id="al-end"
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
            />
          </div>
        </div>
      </div>

      {loading ? (
        <Spinner label="Loading alerts log..." />
      ) : alerts.length === 0 ? (
        <EmptyState
          title="No alerts recorded"
          description="Triggered stop-loss, profit target, and price health alerts appear here."
        />
      ) : (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time (IST)</th>
                <th>Stock</th>
                <th>Rule Type</th>
                <th>Trigger Price</th>
                <th>Reference Price</th>
                <th>Change %</th>
                <th>Sent</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.id}>
                  <td>{a.created_at_ist}</td>
                  <td>
                    <strong>{a.stock_symbol}</strong> ({a.stock_name})
                  </td>
                  <td>
                    <span className="badge badge-neutral">{a.rule_type}</span>
                  </td>
                  <td>{a.trigger_price !== null ? formatINR(a.trigger_price) : "-"}</td>
                  <td>
                    {a.reference_price !== null ? formatINR(a.reference_price) : "-"}
                  </td>
                  <td>{formatPct(a.change_pct)}</td>
                  <td>
                    <span className={`badge ${a.sent_ok ? "badge-ok" : "badge-danger"}`}>
                      {a.sent_ok ? "Yes" : "No"}
                    </span>
                  </td>
                  <td className="wrap-cell">{a.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
