import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import { MonitoringPanel } from "../components/MonitoringPanel.jsx";
import {
  formatPct,
  validateMoneyInput,
  validateWholeNumberInput,
} from "../utils/format.js";

export default function RulesPage() {
  const [stocks, setStocks] = useState([]);
  const [rulesByStock, setRulesByStock] = useState({});
  const [monStatus, setMonStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [selectedStockId, setSelectedStockId] = useState("");
  const [stopLossPct, setStopLossPct] = useState("");
  const [trailingPct, setTrailingPct] = useState("");
  const [profitTargetPct, setProfitTargetPct] = useState("");
  const [cooldownHours, setCooldownHours] = useState("24");
  const [isActive, setIsActive] = useState(true);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);

  function fillFormFromRule(rule) {
    if (!rule) return;
    setStopLossPct(String(rule.stop_loss_pct));
    setTrailingPct(rule.trailing_pct !== null ? String(rule.trailing_pct) : "");
    setProfitTargetPct(
      rule.profit_target_pct !== null ? String(rule.profit_target_pct) : ""
    );
    setCooldownHours(String(rule.cooldown_hours));
    setIsActive(Boolean(rule.is_active));
  }

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [stockRows, mData] = await Promise.all([
        api.getStocks(),
        api.getMonitoringStatus(),
      ]);
      setStocks(stockRows);
      setMonStatus(mData);

      const ruleEntries = await Promise.all(
        stockRows.map(async (s) => [s.id, await api.getStockRule(s.id)])
      );
      const map = Object.fromEntries(ruleEntries);
      setRulesByStock(map);

      if (stockRows.length > 0) {
        const chosen =
          stockRows.find((s) => String(s.id) === selectedStockId) || stockRows[0];
        setSelectedStockId(String(chosen.id));
        fillFormFromRule(map[chosen.id]);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function handleSelectStock(nextId) {
    setSelectedStockId(nextId);
    fillFormFromRule(rulesByStock[Number(nextId)]);
    setError("");
    setSuccess("");
  }

  const currentRule = selectedStockId ? rulesByStock[Number(selectedStockId)] : null;

  async function handleSaveRule(e) {
    e.preventDefault();
    if (!selectedStockId) return;
    setError("");
    setSuccess("");

    const slCheck = validateMoneyInput(stopLossPct, {
      allowZero: false,
      label: "Stop-loss %",
      max: "99.00",
    });
    if (!slCheck.valid) return setError(slCheck.error);

    let trailingVal = null;
    if (trailingPct.trim() !== "") {
      const trCheck = validateMoneyInput(trailingPct, {
        allowZero: false,
        label: "Trailing stop %",
        max: "99.00",
      });
      if (!trCheck.valid) return setError(trCheck.error);
      trailingVal = trCheck.normalized;
    }

    let profitVal = null;
    if (profitTargetPct.trim() !== "") {
      const ptCheck = validateMoneyInput(profitTargetPct, {
        allowZero: false,
        label: "Profit target %",
        max: "1000.00",
      });
      if (!ptCheck.valid) return setError(ptCheck.error);
      profitVal = ptCheck.normalized;
    }

    const cdCheck = validateWholeNumberInput(cooldownHours, {
      min: 0,
      max: 720,
      label: "Cooldown hours",
    });
    if (!cdCheck.valid) return setError(cdCheck.error);

    setSaving(true);
    try {
      const updated = await api.updateStockRule(selectedStockId, {
        stop_loss_pct: slCheck.normalized,
        trailing_pct: trailingVal,
        profit_target_pct: profitVal,
        cooldown_hours: cdCheck.value,
        is_active: isActive,
      });
      setSuccess(`Saved stop-loss rule for ${updated.stock_symbol}.`);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function handleResetRule() {
    if (!currentRule) return;
    setResetting(true);
    setError("");
    setSuccess("");
    try {
      const updated = await api.resetRule(currentRule.id);
      setSuccess(`Cleared alert cooldown for ${updated.stock_symbol}.`);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setResetting(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <h2>Stop-Loss & Alert Rules</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <MonitoringPanel status={monStatus} loading={loading} onUpdated={loadAll} />

      <div className="alert alert-info">
        Default stop-loss by risk tier: <strong>Safe: 5%</strong>,{" "}
        <strong>Moderate: 8%</strong>, <strong>High: 15%</strong>. Alert only — no
        orders are ever placed.
      </div>

      {loading ? (
        <Spinner label="Loading rules..." />
      ) : stocks.length === 0 ? (
        <EmptyState
          title="No stocks configured"
          description="Add stocks in Manage Stocks to configure stop-loss rules."
        />
      ) : (
        <>
          <div className="card" style={{ marginBottom: "1rem" }}>
            <div className="field">
              <label htmlFor="rule-stock">Select Stock</label>
              <select
                id="rule-stock"
                value={selectedStockId}
                onChange={(e) => handleSelectStock(e.target.value)}
              >
                {stocks.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.symbol} — {s.name} ({s.risk_tier})
                  </option>
                ))}
              </select>
            </div>

            <form onSubmit={handleSaveRule}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="r-sl">Stop-Loss %</label>
                  <input
                    id="r-sl"
                    type="text"
                    inputMode="decimal"
                    value={stopLossPct}
                    onChange={(e) => setStopLossPct(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="r-tr">Trailing Stop % (optional)</label>
                  <input
                    id="r-tr"
                    type="text"
                    inputMode="decimal"
                    value={trailingPct}
                    onChange={(e) => setTrailingPct(e.target.value)}
                    placeholder="Leave blank to disable"
                  />
                </div>
                <div className="field">
                  <label htmlFor="r-pt">Profit Target % (optional)</label>
                  <input
                    id="r-pt"
                    type="text"
                    inputMode="decimal"
                    value={profitTargetPct}
                    onChange={(e) => setProfitTargetPct(e.target.value)}
                    placeholder="Leave blank to disable"
                  />
                </div>
                <div className="field">
                  <label htmlFor="r-cd">Cooldown Hours</label>
                  <input
                    id="r-cd"
                    type="number"
                    min="0"
                    max="720"
                    value={cooldownHours}
                    onChange={(e) => setCooldownHours(e.target.value)}
                    required
                  />
                </div>
              </div>

              <div className="checkbox-row">
                <input
                  id="r-active"
                  type="checkbox"
                  checked={isActive}
                  onChange={(e) => setIsActive(e.target.checked)}
                />
                <label htmlFor="r-active">Rule Active</label>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "center" }}>
                <button type="submit" className="btn btn-primary" disabled={saving || resetting}>
                  {saving ? "Saving..." : "Save Rule"}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={handleResetRule}
                  disabled={!currentRule || resetting || saving}
                >
                  {resetting ? "Resetting..." : "Reset Cooldown"}
                </button>
                <span style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
                  Last alerted (IST): {currentRule?.last_alerted_at_ist || "Never"}
                </span>
              </div>
            </form>
          </div>

          <div className="card table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Risk Tier</th>
                  <th>Stop-Loss %</th>
                  <th>Trailing %</th>
                  <th>Profit Target %</th>
                  <th>Cooldown (h)</th>
                  <th>Active</th>
                  <th>Last Alerted (IST)</th>
                </tr>
              </thead>
              <tbody>
                {stocks.map((s) => {
                  const r = rulesByStock[s.id];
                  if (!r) return null;
                  return (
                    <tr key={r.id}>
                      <td>
                        <strong>{r.stock_symbol}</strong>
                      </td>
                      <td style={{ textTransform: "capitalize" }}>{r.risk_tier}</td>
                      <td>{formatPct(r.stop_loss_pct)}</td>
                      <td>{r.trailing_pct !== null ? formatPct(r.trailing_pct) : "-"}</td>
                      <td>
                        {r.profit_target_pct !== null
                          ? formatPct(r.profit_target_pct)
                          : "-"}
                      </td>
                      <td>{r.cooldown_hours}</td>
                      <td>
                        <span className={`badge ${r.is_active ? "badge-ok" : "badge-neutral"}`}>
                          {r.is_active ? "Yes" : "No"}
                        </span>
                      </td>
                      <td>{r.last_alerted_at_ist || "Never"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
