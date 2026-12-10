import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR, formatPct } from "../utils/format.js";

function affordabilityBadge(status) {
  if (status === "NOT AFFORDABLE") return "badge-danger";
  if (status === "AFFORDABLE") return "badge-ok";
  return "badge-neutral";
}

export default function AffordabilityPage() {
  const [portfolio, setPortfolio] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      try {
        const data = await api.getPortfolio();
        if (!cancelled) setPortfolio(data);
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, []);

  const activeItems = (portfolio?.items || []).filter((item) => item.is_active);

  return (
    <div>
      <div className="section-header">
        <h2>Affordability</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />

      {loading ? (
        <Spinner label="Loading affordability calculations..." />
      ) : portfolio ? (
        <>
          <Banner kind="warning" message={portfolio.target_pct_warning} />

          <div className="metrics-grid">
            <div className="card">
              <div className="metric-label">Portfolio Budget</div>
              <div className="metric-value">{formatINR(portfolio.portfolio_budget)}</div>
            </div>
            <div className="card">
              <div className="metric-label">Available Broker Cash</div>
              <div className="metric-value">{formatINR(portfolio.broker_cash)}</div>
            </div>
          </div>

          {activeItems.length === 0 ? (
            <EmptyState
              title="No active stocks configured"
              description="Add active stocks in Manage Stocks to see target share affordability."
            />
          ) : (
            <div className="card table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Name</th>
                    <th>Target %</th>
                    <th>Target Amount</th>
                    <th>Current Price</th>
                    <th>Shares Possible</th>
                    <th>Cost</th>
                    <th>Leftover</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {activeItems.map((item) => (
                    <tr key={item.stock_id}>
                      <td>
                        <strong>{item.symbol}</strong>
                      </td>
                      <td>{item.name}</td>
                      <td>{formatPct(item.target_pct)}</td>
                      <td>{formatINR(item.target_amount)}</td>
                      <td>
                        {item.current_price !== null
                          ? formatINR(item.current_price)
                          : "Not set"}
                      </td>
                      <td>
                        {item.shares_possible !== null ? item.shares_possible : "-"}
                      </td>
                      <td>
                        {item.affordability_cost !== null
                          ? formatINR(item.affordability_cost)
                          : "-"}
                      </td>
                      <td>
                        {item.leftover_cash !== null
                          ? formatINR(item.leftover_cash)
                          : "-"}
                      </td>
                      <td>
                        <span className={`badge ${affordabilityBadge(item.affordability_status)}`}>
                          {item.affordability_status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}
