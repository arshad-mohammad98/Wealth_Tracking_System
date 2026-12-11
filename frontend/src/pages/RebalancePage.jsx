import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR, formatPct, validateMoneyInput } from "../utils/format.js";

function actionBadgeClass(action) {
  if (action === "BUY") return "badge-ok";
  if (action === "SELL") return "badge-danger";
  return "badge-neutral";
}

export default function RebalancePage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  // Settings form inputs
  const [minTradeValue, setMinTradeValue] = useState("500.00");
  const [chargesPct, setChargesPct] = useState("0.50");
  const [driftThreshold, setDriftThreshold] = useState("5.00");
  const [savingSettings, setSavingSettings] = useState(false);

  async function loadAll(isRefresh = false) {
    if (isRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError("");
    try {
      const [rebData, settingsData] = await Promise.all([
        api.getRebalance(),
        api.getSettings(),
      ]);
      setData(rebData);
      setMinTradeValue(String(settingsData.min_trade_value));
      setChargesPct(String(settingsData.estimated_charges_pct));
      setDriftThreshold(String(settingsData.drift_threshold));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }

  useEffect(() => {
    loadAll(false);
  }, []);

  async function handleSaveSettings(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const minTradeCheck = validateMoneyInput(minTradeValue, {
      allowZero: true,
      label: "Minimum trade value",
    });
    if (!minTradeCheck.valid) {
      setError(minTradeCheck.error);
      return;
    }

    const chargesCheck = validateMoneyInput(chargesPct, {
      allowZero: true,
      label: "Estimated charges %",
      max: "10.00",
    });
    if (!chargesCheck.valid) {
      setError(chargesCheck.error);
      return;
    }

    const driftCheck = validateMoneyInput(driftThreshold, {
      allowZero: true,
      label: "Drift threshold %",
      max: "100.00",
    });
    if (!driftCheck.valid) {
      setError(driftCheck.error);
      return;
    }

    setSavingSettings(true);
    try {
      await api.updateSettings({
        min_trade_value: minTradeCheck.normalized,
        estimated_charges_pct: chargesCheck.normalized,
        drift_threshold: driftCheck.normalized,
      });
      setSuccess("Updated rebalancing thresholds.");
      await loadAll(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingSettings(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <h2>Rebalance Suggestions</h2>
        <button
          type="button"
          className="btn btn-primary"
          disabled={loading || refreshing}
          onClick={() => loadAll(true)}
        >
          {refreshing ? "Refreshing..." : "Refresh Suggestions"}
        </button>
      </div>

      <Banner
        kind="info"
        message={
          data?.disclaimer ||
          "Suggestions only. No orders are placed. Place orders yourself in your broker app."
        }
      />

      {data?.target_pct_warning ? (
        <Banner kind="warning" message={data.target_pct_warning} />
      ) : null}

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Rebalance Thresholds</h3>
        </div>
        <form onSubmit={handleSaveSettings}>
          <div className="form-grid" style={{ alignItems: "end" }}>
            <div className="field">
              <label htmlFor="reb-min-trade">Minimum Trade Value (Rs)</label>
              <input
                id="reb-min-trade"
                type="text"
                inputMode="decimal"
                value={minTradeValue}
                onChange={(e) => setMinTradeValue(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="reb-charges">Estimated Charges (%)</label>
              <input
                id="reb-charges"
                type="text"
                inputMode="decimal"
                value={chargesPct}
                onChange={(e) => setChargesPct(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="reb-drift">Drift Threshold (%)</label>
              <input
                id="reb-drift"
                type="text"
                inputMode="decimal"
                value={driftThreshold}
                onChange={(e) => setDriftThreshold(e.target.value)}
              />
            </div>
            <div>
              <button type="submit" className="btn" disabled={savingSettings}>
                {savingSettings ? "Saving..." : "Save Settings"}
              </button>
            </div>
          </div>
        </form>
      </div>

      {loading ? (
        <Spinner label="Computing rebalancing suggestions..." />
      ) : !data ? null : (
        <>
          <div className="metrics-grid">
            <div className="card">
              <div className="metric-label">Total Portfolio Value</div>
              <div className="metric-value">{formatINR(data.total_portfolio_value)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Broker Cash</div>
              <div className="metric-value">{formatINR(data.broker_cash)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Est. Net Sell Proceeds</div>
              <div className="metric-value">{formatINR(data.estimated_sell_proceeds_net)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Est. Buy Cost</div>
              <div className="metric-value">{formatINR(data.estimated_buy_cost)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Est. Leftover Cash</div>
              <div className="metric-value">{formatINR(data.estimated_leftover_cash)}</div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Per-Stock Suggestions</h3>
              <span style={{ color: "var(--text-muted)", fontSize: "0.86rem" }}>
                Total target allocation: {formatPct(data.total_target_pct)}
              </span>
            </div>

            {data.items.length === 0 ? (
              <EmptyState
                title="No active stocks"
                description="Add active stocks on Manage Stocks to compute rebalancing suggestions."
              />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Stock</th>
                      <th>Current %</th>
                      <th>Target %</th>
                      <th>Drift</th>
                      <th>Action</th>
                      <th>Shares</th>
                      <th>Amount</th>
                      <th>Reason &amp; Notes</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((item) => (
                      <tr key={item.stock_id}>
                        <td>
                          <strong>{item.symbol}</strong>
                          <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                            {item.name} •{" "}
                            {item.current_price ? formatINR(item.current_price) : "No price"} (
                            {item.price_freshness})
                          </div>
                        </td>
                        <td>{formatPct(item.current_pct)}</td>
                        <td>{formatPct(item.target_pct)}</td>
                        <td>
                          {Number(item.drift_pct) > 0 ? `+${item.drift_pct}%` : `${item.drift_pct}%`}
                        </td>
                        <td>
                          <span className={`badge ${actionBadgeClass(item.action)}`}>
                            {item.action}
                          </span>
                        </td>
                        <td>{item.shares}</td>
                        <td>{formatINR(item.estimated_amount)}</td>
                        <td className="wrap-cell">
                          <div>{item.reason}</div>
                          {item.tax_note ? (
                            <div
                              style={{
                                marginTop: "0.25rem",
                                fontSize: "0.82rem",
                                color: "var(--text-muted)",
                              }}
                            >
                              {item.tax_note}
                            </div>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
