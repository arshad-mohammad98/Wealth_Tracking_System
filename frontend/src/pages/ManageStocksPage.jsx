import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import {
  formatINR,
  formatPct,
  paiseToString,
  parseMoneyToPaise,
  validateMoneyInput,
  validateWholeNumberInput,
} from "../utils/format.js";

export default function ManageStocksPage() {
  const [stocks, setStocks] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [budget, setBudget] = useState("3000.00");
  const [driftThreshold, setDriftThreshold] = useState("5.00");
  const [monitorInterval, setMonitorInterval] = useState("5");
  const [savingSettings, setSavingSettings] = useState(false);

  const [newSymbol, setNewSymbol] = useState("");
  const [newYahooSymbol, setNewYahooSymbol] = useState("");
  const [newName, setNewName] = useState("");
  const [newRiskTier, setNewRiskTier] = useState("safe");
  const [newTargetPct, setNewTargetPct] = useState("25.00");
  const [newInitPrice, setNewInitPrice] = useState("");
  const [addingStock, setAddingStock] = useState(false);

  const [selectedId, setSelectedId] = useState("");
  const [editSymbol, setEditSymbol] = useState("");
  const [editYahooSymbol, setEditYahooSymbol] = useState("");
  const [editName, setEditName] = useState("");
  const [editRiskTier, setEditRiskTier] = useState("safe");
  const [editTargetPct, setEditTargetPct] = useState("");
  const [editActive, setEditActive] = useState(true);
  const [manualPrice, setManualPrice] = useState("");
  const [savingStock, setSavingStock] = useState(false);
  const [savingPrice, setSavingPrice] = useState(false);

  function populateEditForm(stock) {
    if (!stock) return;
    setEditSymbol(stock.symbol);
    setEditYahooSymbol(stock.yahoo_symbol || "");
    setEditName(stock.name);
    setEditRiskTier(stock.risk_tier);
    setEditTargetPct(String(stock.target_pct));
    setEditActive(Boolean(stock.is_active));
    setManualPrice(stock.current_price !== null ? String(stock.current_price) : "");
  }

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [stockRows, settings] = await Promise.all([
        api.getStocks(),
        api.getSettings(),
      ]);
      setStocks(stockRows);
      setBudget(String(settings.portfolio_budget));
      setDriftThreshold(String(settings.drift_threshold));
      setMonitorInterval(String(settings.monitor_interval_minutes));

      if (stockRows.length > 0) {
        const chosen =
          stockRows.find((s) => String(s.id) === selectedId) || stockRows[0];
        setSelectedId(String(chosen.id));
        populateEditForm(chosen);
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
    setSelectedId(nextId);
    const chosen = stocks.find((s) => String(s.id) === nextId);
    populateEditForm(chosen);
  }

  async function handleSaveSettings(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const bCheck = validateMoneyInput(budget, { allowZero: false, label: "Portfolio budget" });
    if (!bCheck.valid) return setError(bCheck.error);
    const dCheck = validateMoneyInput(driftThreshold, {
      allowZero: true,
      label: "Drift threshold",
      max: "100.00",
    });
    if (!dCheck.valid) return setError(dCheck.error);
    const iCheck = validateWholeNumberInput(monitorInterval, {
      min: 1,
      max: 1440,
      label: "Monitor interval",
    });
    if (!iCheck.valid) return setError(iCheck.error);

    setSavingSettings(true);
    try {
      await api.updateSettings({
        portfolio_budget: bCheck.normalized,
        drift_threshold: dCheck.normalized,
        monitor_interval_minutes: iCheck.value,
      });
      setSuccess("Updated portfolio and monitoring settings.");
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingSettings(false);
    }
  }

  async function handleAddStock(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const tCheck = validateMoneyInput(newTargetPct, {
      allowZero: true,
      label: "Target %",
      max: "100.00",
    });
    if (!tCheck.valid) return setError(tCheck.error);

    let priceNormalized = null;
    if (newInitPrice.trim() !== "") {
      const pCheck = validateMoneyInput(newInitPrice, {
        allowZero: false,
        label: "Initial price",
      });
      if (!pCheck.valid) return setError(pCheck.error);
      priceNormalized = pCheck.normalized;
    }

    setAddingStock(true);
    try {
      const created = await api.createStock({
        symbol: newSymbol.trim(),
        yahoo_symbol: newYahooSymbol.trim() || null,
        name: newName.trim(),
        risk_tier: newRiskTier,
        target_pct: tCheck.normalized,
        current_price: priceNormalized,
      });
      setNewSymbol("");
      setNewYahooSymbol("");
      setNewName("");
      setNewInitPrice("");
      setSuccess(
        `Added ${created.symbol}.${created.warning ? ` Note: ${created.warning}` : ""}`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setAddingStock(false);
    }
  }

  async function handleUpdatePrice(e) {
    e.preventDefault();
    if (!selectedId) return;
    setError("");
    setSuccess("");

    const pCheck = validateMoneyInput(manualPrice, {
      allowZero: false,
      label: "Current price",
    });
    if (!pCheck.valid) return setError(pCheck.error);

    setSavingPrice(true);
    try {
      const updated = await api.updateStockPrice(selectedId, pCheck.normalized);
      setSuccess(
        `Updated ${updated.symbol} price to ${formatINR(updated.current_price)}.`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingPrice(false);
    }
  }

  async function handleUpdateStock(e) {
    e.preventDefault();
    if (!selectedId) return;
    setError("");
    setSuccess("");

    const tCheck = validateMoneyInput(editTargetPct, {
      allowZero: true,
      label: "Target %",
      max: "100.00",
    });
    if (!tCheck.valid) return setError(tCheck.error);

    setSavingStock(true);
    try {
      const updated = await api.updateStock(selectedId, {
        symbol: editSymbol.trim(),
        yahoo_symbol: editYahooSymbol.trim() || null,
        name: editName.trim(),
        risk_tier: editRiskTier,
        target_pct: tCheck.normalized,
        is_active: editActive,
      });
      setSuccess(
        `Updated ${updated.symbol}.${updated.warning ? ` Note: ${updated.warning}` : ""}`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingStock(false);
    }
  }

  const activeTargetPaise = stocks
    .filter((s) => s.is_active)
    .reduce((acc, s) => acc + parseMoneyToPaise(s.target_pct), 0n);
  const targetSumMismatch = activeTargetPaise !== 10000n;

  return (
    <div>
      <div className="section-header">
        <h2>Manage Stocks</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      {loading ? (
        <Spinner label="Loading stocks and settings..." />
      ) : (
        <>
          {targetSumMismatch ? (
            <Banner
              kind="warning"
              message={`Active stock target percentages sum to ${paiseToString(
                activeTargetPaise
              )}% (expected 100.00%).`}
            />
          ) : null}

          <div className="card" style={{ marginBottom: "1rem" }}>
            <h3 className="card-title" style={{ marginBottom: "0.75rem" }}>
              Portfolio & Monitoring Settings
            </h3>
            <form onSubmit={handleSaveSettings}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="set-budget">Portfolio Budget (Rs)</label>
                  <input
                    id="set-budget"
                    type="text"
                    inputMode="decimal"
                    value={budget}
                    onChange={(e) => setBudget(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="set-drift">Drift Threshold (%)</label>
                  <input
                    id="set-drift"
                    type="text"
                    inputMode="decimal"
                    value={driftThreshold}
                    onChange={(e) => setDriftThreshold(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="set-interval">Monitor Interval (min)</label>
                  <input
                    id="set-interval"
                    type="number"
                    min="1"
                    max="1440"
                    value={monitorInterval}
                    onChange={(e) => setMonitorInterval(e.target.value)}
                    required
                  />
                </div>
              </div>
              <button type="submit" className="btn btn-primary" disabled={savingSettings}>
                {savingSettings ? "Saving..." : "Save Settings"}
              </button>
            </form>
          </div>

          <div className="two-col-grid">
            <div className="card">
              <h3 className="card-title" style={{ marginBottom: "0.75rem" }}>
                Add Stock
              </h3>
              <form onSubmit={handleAddStock}>
                <div className="field">
                  <label htmlFor="new-sym">Symbol (e.g., RELIANCE)</label>
                  <input
                    id="new-sym"
                    type="text"
                    value={newSymbol}
                    onChange={(e) => setNewSymbol(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-ysym">Yahoo Symbol (e.g., RELIANCE.NS)</label>
                  <input
                    id="new-ysym"
                    type="text"
                    value={newYahooSymbol}
                    onChange={(e) => setNewYahooSymbol(e.target.value)}
                    placeholder="Optional"
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-name">Company Name</label>
                  <input
                    id="new-name"
                    type="text"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    required
                  />
                </div>
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="new-tier">Risk Tier</label>
                    <select
                      id="new-tier"
                      value={newRiskTier}
                      onChange={(e) => setNewRiskTier(e.target.value)}
                    >
                      <option value="safe">Safe</option>
                      <option value="moderate">Moderate</option>
                      <option value="high">High</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="new-target">Target %</label>
                    <input
                      id="new-target"
                      type="text"
                      inputMode="decimal"
                      value={newTargetPct}
                      onChange={(e) => setNewTargetPct(e.target.value)}
                      required
                    />
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="new-price">Initial Current Price (Rs, optional)</label>
                  <input
                    id="new-price"
                    type="text"
                    inputMode="decimal"
                    value={newInitPrice}
                    onChange={(e) => setNewInitPrice(e.target.value)}
                    placeholder="Leave blank if unset"
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={addingStock}>
                  {addingStock ? "Adding..." : "Add Stock"}
                </button>
              </form>
            </div>

            <div className="card">
              <h3 className="card-title" style={{ marginBottom: "0.75rem" }}>
                Edit Stock & Manual Price
              </h3>
              {stocks.length === 0 ? (
                <EmptyState
                  title="No stocks configured"
                  description="Add a stock on the left to edit it or set its manual price."
                />
              ) : (
                <>
                  <div className="field">
                    <label htmlFor="edit-select">Select Stock</label>
                    <select
                      id="edit-select"
                      value={selectedId}
                      onChange={(e) => handleSelectStock(e.target.value)}
                    >
                      {stocks.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.symbol} — {s.name}
                          {s.is_active ? "" : " (Inactive)"}
                        </option>
                      ))}
                    </select>
                  </div>

                  <form onSubmit={handleUpdatePrice} style={{ marginBottom: "1.1rem" }}>
                    <div className="form-grid" style={{ alignItems: "end" }}>
                      <div className="field" style={{ marginBottom: 0 }}>
                        <label htmlFor="manual-price">Manual Current Price (Rs)</label>
                        <input
                          id="manual-price"
                          type="text"
                          inputMode="decimal"
                          value={manualPrice}
                          onChange={(e) => setManualPrice(e.target.value)}
                          placeholder="0.00"
                          required
                        />
                      </div>
                      <button type="submit" className="btn" disabled={savingPrice}>
                        {savingPrice ? "Updating..." : "Update Current Price"}
                      </button>
                    </div>
                  </form>

                  <form onSubmit={handleUpdateStock}>
                    <div className="form-grid">
                      <div className="field">
                        <label htmlFor="edit-sym">Symbol</label>
                        <input
                          id="edit-sym"
                          type="text"
                          value={editSymbol}
                          onChange={(e) => setEditSymbol(e.target.value)}
                          required
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="edit-ysym">Yahoo Symbol</label>
                        <input
                          id="edit-ysym"
                          type="text"
                          value={editYahooSymbol}
                          onChange={(e) => setEditYahooSymbol(e.target.value)}
                        />
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor="edit-name">Name</label>
                      <input
                        id="edit-name"
                        type="text"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        required
                      />
                    </div>
                    <div className="form-grid">
                      <div className="field">
                        <label htmlFor="edit-tier">Risk Tier</label>
                        <select
                          id="edit-tier"
                          value={editRiskTier}
                          onChange={(e) => setEditRiskTier(e.target.value)}
                        >
                          <option value="safe">Safe</option>
                          <option value="moderate">Moderate</option>
                          <option value="high">High</option>
                        </select>
                      </div>
                      <div className="field">
                        <label htmlFor="edit-target">Target %</label>
                        <input
                          id="edit-target"
                          type="text"
                          inputMode="decimal"
                          value={editTargetPct}
                          onChange={(e) => setEditTargetPct(e.target.value)}
                          required
                        />
                      </div>
                    </div>
                    <div className="checkbox-row">
                      <input
                        id="edit-active"
                        type="checkbox"
                        checked={editActive}
                        onChange={(e) => setEditActive(e.target.checked)}
                      />
                      <label htmlFor="edit-active">Active</label>
                    </div>
                    <button type="submit" className="btn btn-primary" disabled={savingStock}>
                      {savingStock ? "Saving..." : "Save Stock Changes"}
                    </button>
                  </form>
                </>
              )}
            </div>
          </div>

          {stocks.length > 0 ? (
            <div className="card table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Yahoo Symbol</th>
                    <th>Name</th>
                    <th>Risk Tier</th>
                    <th>Target %</th>
                    <th>Current Price</th>
                    <th>Highest Since Buy</th>
                    <th>Updated (IST)</th>
                    <th>Active</th>
                  </tr>
                </thead>
                <tbody>
                  {stocks.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <strong>{s.symbol}</strong>
                      </td>
                      <td>{s.yahoo_symbol || "-"}</td>
                      <td>{s.name}</td>
                      <td style={{ textTransform: "capitalize" }}>{s.risk_tier}</td>
                      <td>{formatPct(s.target_pct)}</td>
                      <td>{s.current_price !== null ? formatINR(s.current_price) : "Not set"}</td>
                      <td>
                        {s.highest_price_since_buy !== null
                          ? formatINR(s.highest_price_since_buy)
                          : "-"}
                      </td>
                      <td>{s.price_updated_at_ist || "-"}</td>
                      <td>{s.is_active ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
