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
import { MonitoringPanel } from "../components/MonitoringPanel.jsx";
import { formatINR, formatPct, parseMoneyToPaise } from "../utils/format.js";

function plClass(value) {
  if (value === null || value === undefined || value === "") return "";
  try {
    const p = parseMoneyToPaise(value);
    if (p > 0n) return "profit-text";
    if (p < 0n) return "loss-text";
  } catch {
    return "";
  }
  return "";
}

function statusBadgeClass(status) {
  if (status === "OK") return "badge-ok";
  if (status === "NEAR") return "badge-near";
  if (status === "TRIGGERED") return "badge-triggered";
  return "badge-neutral";
}

function freshnessBadgeClass(freshness) {
  if (freshness === "FRESH") return "badge-ok";
  if (freshness === "STALE") return "badge-near";
  return "badge-neutral";
}

function PriceTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="card" style={{ padding: "0.5rem 0.75rem" }}>
      <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>{label}</div>
      <div style={{ fontWeight: 700 }}>{formatINR(row.rawPrice)}</div>
    </div>
  );
}

export default function PortfolioPage() {
  const [portfolio, setPortfolio] = useState(null);
  const [monStatus, setMonStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [chartStockId, setChartStockId] = useState("");
  const [history, setHistory] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  async function loadData() {
    setLoading(true);
    setError("");
    try {
      const [pData, mData] = await Promise.all([
        api.getPortfolio(),
        api.getMonitoringStatus(),
      ]);
      setPortfolio(pData);
      setMonStatus(mData);
      if (pData.items?.length > 0) {
        setChartStockId((prev) =>
          prev && pData.items.some((i) => String(i.stock_id) === prev)
            ? prev
            : String(pData.items[0].stock_id)
        );
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadData();
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function loadHistory() {
      if (!chartStockId) {
        setHistory([]);
        return;
      }
      setLoadingHistory(true);
      try {
        const rows = await api.getPriceHistory(chartStockId);
        if (!cancelled) setHistory(rows);
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoadingHistory(false);
      }
    }
    loadHistory();
    return () => {
      cancelled = true;
    };
  }, [chartStockId, portfolio]);

  async function handleRefreshPrices() {
    setRefreshing(true);
    setError("");
    setSuccess("");
    try {
      const res = await api.refreshPrices();
      const updated = res.updated_symbols?.length
        ? res.updated_symbols.join(", ")
        : "none";
      let msg = `Updated: ${updated} | Alerts triggered: ${res.alerts_created} (Telegram sent: ${res.alerts_sent_ok}).`;
      const skippedKeys = Object.keys(res.skipped_symbols || {});
      const errKeys = Object.keys(res.errors || {});
      if (skippedKeys.length) {
        msg += ` Skipped: ${skippedKeys.map((k) => `${k} (${res.skipped_symbols[k]})`).join("; ")}.`;
      }
      if (errKeys.length) {
        msg += ` Errors: ${errKeys.map((k) => `${k} (${res.errors[k]})`).join("; ")}.`;
      }
      setSuccess(msg);
      await loadData();
    } catch (err) {
      setError(err.message);
    } finally {
      setRefreshing(false);
    }
  }

  const chartData = history.map((pt) => ({
    time: pt.fetched_at_ist,
    plotPrice: Number(pt.price),
    rawPrice: pt.price,
  }));

  return (
    <div>
      <div className="section-header">
        <h2>Portfolio</h2>
        <button
          type="button"
          className="btn btn-primary"
          onClick={handleRefreshPrices}
          disabled={refreshing || loading}
        >
          {refreshing ? "Refreshing..." : "Refresh Prices"}
        </button>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <MonitoringPanel status={monStatus} loading={loading} onUpdated={loadData} />

      {loading ? (
        <Spinner label="Loading portfolio..." />
      ) : portfolio ? (
        <>
          <Banner kind="warning" message={portfolio.target_pct_warning} />

          <div className="metrics-grid">
            <div className="card">
              <div className="metric-label">Broker Cash</div>
              <div className="metric-value">{formatINR(portfolio.broker_cash)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Invested Value</div>
              <div className="metric-value">{formatINR(portfolio.total_invested)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Current Value</div>
              <div className="metric-value">{formatINR(portfolio.total_current_value)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Unrealized P/L</div>
              <div className={`metric-value ${plClass(portfolio.total_unrealized_pl)}`}>
                {formatINR(portfolio.total_unrealized_pl)}
              </div>
              <div className={`metric-sub ${plClass(portfolio.total_unrealized_pl_pct)}`}>
                {formatPct(portfolio.total_unrealized_pl_pct)}
              </div>
            </div>
            <div className="card">
              <div className="metric-label">Realized P/L</div>
              <div className={`metric-value ${plClass(portfolio.total_realized_pl)}`}>
                {formatINR(portfolio.total_realized_pl)}
              </div>
            </div>
          </div>

          {portfolio.items?.length === 0 ? (
            <EmptyState
              title="No stocks in portfolio"
              description="Add stocks in Manage Stocks to begin tracking holdings and stop-loss rules."
            />
          ) : (
            <>
              <div className="card table-wrap" style={{ marginBottom: "1.25rem" }}>
                <table>
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th>Name</th>
                      <th>Qty</th>
                      <th>Avg Price</th>
                      <th>Current Price</th>
                      <th>Freshness</th>
                      <th>Invested</th>
                      <th>Current Value</th>
                      <th>Unrealized P/L</th>
                      <th>P/L %</th>
                      <th>Realized P/L</th>
                      <th>Stop-Loss</th>
                      <th>Dist to Stop</th>
                      <th>Status</th>
                      <th>Target %</th>
                      <th>Actual %</th>
                      <th>Drift</th>
                      <th>Drift Flag</th>
                    </tr>
                  </thead>
                  <tbody>
                    {portfolio.items.map((item) => (
                      <tr key={item.stock_id}>
                        <td>
                          <strong>{item.symbol}</strong>
                        </td>
                        <td>{item.name}</td>
                        <td>{item.quantity_held}</td>
                        <td>{formatINR(item.average_buy_price)}</td>
                        <td>
                          {item.current_price !== null
                            ? formatINR(item.current_price)
                            : "Not set"}
                        </td>
                        <td>
                          <span className={`badge ${freshnessBadgeClass(item.price_freshness)}`}>
                            {item.price_freshness}
                          </span>
                        </td>
                        <td>{formatINR(item.invested_amount)}</td>
                        <td>
                          {item.current_value !== null
                            ? formatINR(item.current_value)
                            : "Not set"}
                        </td>
                        <td className={plClass(item.unrealized_pl)}>
                          {item.unrealized_pl !== null
                            ? formatINR(item.unrealized_pl)
                            : "-"}
                        </td>
                        <td className={plClass(item.unrealized_pl_pct)}>
                          {formatPct(item.unrealized_pl_pct)}
                        </td>
                        <td className={plClass(item.realized_pl)}>
                          {formatINR(item.realized_pl)}
                        </td>
                        <td>
                          {item.stop_loss_price !== null
                            ? formatINR(item.stop_loss_price)
                            : "-"}
                        </td>
                        <td>{formatPct(item.distance_to_stop_pct)}</td>
                        <td>
                          <span className={`badge ${statusBadgeClass(item.rule_status)}`}>
                            {item.rule_status}
                          </span>
                        </td>
                        <td>{formatPct(item.target_pct)}</td>
                        <td>{formatPct(item.actual_pct)}</td>
                        <td>{formatPct(item.drift_pct)}</td>
                        <td>
                          {item.drift_flag ? (
                            <span className="badge badge-near">DRIFT</span>
                          ) : (
                            <span className="badge badge-ok">OK</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div style={{ marginTop: "0.65rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Budget: {formatINR(portfolio.portfolio_budget)} • Drift Threshold: ±
                  {portfolio.drift_threshold} pp • Alert only: no automated orders are placed.
                </div>
              </div>

              <div className="card">
                <div className="card-header">
                  <h3 className="card-title">Price History Chart</h3>
                  <div style={{ minWidth: "240px" }}>
                    <select
                      aria-label="Select stock for price chart"
                      value={chartStockId}
                      onChange={(e) => setChartStockId(e.target.value)}
                      style={{
                        width: "100%",
                        padding: "0.45rem 0.6rem",
                        borderRadius: "8px",
                        border: "1px solid var(--border)",
                        background: "var(--surface-alt)",
                        color: "var(--text)",
                      }}
                    >
                      {portfolio.items.map((item) => (
                        <option key={item.stock_id} value={item.stock_id}>
                          {item.symbol} — {item.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {loadingHistory ? (
                  <Spinner label="Loading price history..." />
                ) : chartData.length === 0 ? (
                  <EmptyState
                    title="No price history recorded"
                    description="Fetch or manually update prices to plot history."
                  />
                ) : (
                  <div style={{ width: "100%", height: 280 }}>
                    <ResponsiveContainer>
                      <LineChart data={chartData} margin={{ top: 10, right: 16, left: 8, bottom: 8 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                        <XAxis dataKey="time" stroke="var(--text-muted)" />
                        <YAxis stroke="var(--text-muted)" domain={["auto", "auto"]} />
                        <Tooltip content={<PriceTooltip />} />
                        <Line
                          type="monotone"
                          dataKey="plotPrice"
                          stroke="var(--primary)"
                          strokeWidth={2}
                          dot={{ r: 3 }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>
            </>
          )}
        </>
      ) : null}
    </div>
  );
}
