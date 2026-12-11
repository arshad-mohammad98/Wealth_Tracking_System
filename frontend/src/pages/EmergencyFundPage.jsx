import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, Spinner } from "../components/Common.jsx";
import {
  formatINR,
  validateMoneyInput,
  validateWholeNumberInput,
} from "../utils/format.js";

function getEmergencyBadgeAndFill(status) {
  switch (status) {
    case "Safe":
      return { badge: "badge-ok", fill: "progress-fill-ok" };
    case "Building":
      return { badge: "badge-near", fill: "progress-fill-behind" };
    case "Low":
      return { badge: "badge-danger", fill: "progress-fill-missed" };
    default:
      return { badge: "badge-neutral", fill: "progress-fill-completed" };
  }
}

export default function EmergencyFundPage() {
  const [data, setData] = useState(null);
  const [accounts, setAccounts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  // Settings form state
  const [targetMonths, setTargetMonths] = useState("6");
  const [lookbackMonths, setLookbackMonths] = useState("3");
  const [selectedAccountIds, setSelectedAccountIds] = useState([]);
  const [manualOverride, setManualOverride] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);

  // Create Goal form state
  const [goalName, setGoalName] = useState("Emergency Fund Target");
  const [creatingGoal, setCreatingGoal] = useState(false);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [efData, accRows] = await Promise.all([
        api.getEmergencyFund(),
        api.getAccounts(),
      ]);
      setData(efData);
      setAccounts(accRows);
      setTargetMonths(String(efData.target_months));
      setLookbackMonths(String(efData.lookback_months));
      setSelectedAccountIds(efData.account_ids || []);
      setManualOverride(
        efData.manual_monthly_expense !== null && efData.manual_monthly_expense !== undefined
          ? String(efData.manual_monthly_expense)
          : ""
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, []);

  function toggleAccount(accId) {
    setSelectedAccountIds((prev) =>
      prev.includes(accId) ? prev.filter((id) => id !== accId) : [...prev, accId]
    );
  }

  async function handleSaveSettings(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const targetCheck = validateWholeNumberInput(targetMonths, {
      min: 1,
      max: 60,
      label: "Target months",
    });
    if (!targetCheck.valid) {
      setError(targetCheck.error);
      return;
    }

    const lookbackCheck = validateWholeNumberInput(lookbackMonths, {
      min: 1,
      max: 24,
      label: "Lookback months",
    });
    if (!lookbackCheck.valid) {
      setError(lookbackCheck.error);
      return;
    }

    if (selectedAccountIds.length === 0) {
      setError("Select at least one bucket account to count toward the emergency fund.");
      return;
    }

    let manualVal = null;
    let clearOverride = false;
    if (manualOverride.trim() === "") {
      clearOverride = true;
    } else {
      const manualCheck = validateMoneyInput(manualOverride, {
        label: "Manual monthly expense",
      });
      if (!manualCheck.valid) {
        setError(manualCheck.error);
        return;
      }
      manualVal = manualCheck.normalized;
    }

    setSavingSettings(true);
    try {
      await api.updateEmergencyFundSettings({
        target_months: targetCheck.value,
        lookback_months: lookbackCheck.value,
        account_ids: selectedAccountIds,
        manual_monthly_expense: manualVal,
        clear_manual_override: clearOverride,
      });
      setSuccess("Updated emergency fund settings.");
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingSettings(false);
    }
  }

  async function handleCreateGoal() {
    setError("");
    setSuccess("");
    setCreatingGoal(true);
    try {
      const created = await api.createEmergencyFundGoal({
        name: goalName.trim() || "Emergency Fund Target",
        priority: 1,
      });
      setSuccess(
        `Created goal '${created.name}' on Bank C targeting ${formatINR(created.target_amount)} by ${created.deadline}.`
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setCreatingGoal(false);
    }
  }

  const style = getEmergencyBadgeAndFill(data?.status);
  const pctNum = Math.min(100, Math.max(0, Number(data?.progress_pct) || 0));

  return (
    <div>
      <div className="section-header">
        <h2>Emergency Fund Tracker</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      {loading ? (
        <Spinner label="Calculating emergency fund..." />
      ) : data ? (
        <>
          {!data.has_enough_data ? (
            <Banner
              kind="warning"
              message="Not enough expense data yet to calculate your monthly average. Record expenses in Add Transaction or set a Manual Monthly Expense Override below."
            />
          ) : null}

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Coverage Status</h3>
                <div className="metric-sub">
                  Counted buckets: <strong>{data.account_names.join(", ") || "None"}</strong>
                </div>
              </div>
              <span className={`badge ${style.badge}`}>{data.status}</span>
            </div>

            <div className="metrics-grid" style={{ marginTop: "0.5rem" }}>
              <div className="card">
                <div className="metric-label">Current Saved</div>
                <div className="metric-value">{formatINR(data.current_amount)}</div>
              </div>
              <div className="card">
                <div className="metric-label">Target ({data.target_months} Months)</div>
                <div className="metric-value">
                  {data.has_enough_data ? formatINR(data.target_amount) : "—"}
                </div>
              </div>
              <div className="card">
                <div className="metric-label">Months Covered</div>
                <div className="metric-value">
                  {data.has_enough_data ? `${data.months_covered} mo` : "not enough data"}
                </div>
              </div>
              <div className="card">
                <div className="metric-label">Shortfall</div>
                <div className="metric-value">
                  {data.has_enough_data ? formatINR(data.shortfall) : "—"}
                </div>
              </div>
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                fontSize: "0.9rem",
                marginTop: "0.25rem",
              }}
            >
              <span>
                Monthly Expense Base:{" "}
                <strong>
                  {data.has_enough_data
                    ? `${formatINR(data.avg_monthly_expense)} (${
                        data.expense_source === "manual_override"
                          ? "manual override"
                          : `${data.lookback_months}m avg`
                      })`
                    : "not enough data"}
                </strong>
              </span>
              <span>{data.has_enough_data ? `${data.progress_pct}%` : "0%"}</span>
            </div>

            <div
              className="progress-track"
              role="progressbar"
              aria-valuenow={pctNum}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div className={`progress-fill ${style.fill}`} style={{ width: `${pctNum}%` }} />
            </div>

            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "0.6rem",
                alignItems: "center",
                justifyContent: "space-between",
                marginTop: "0.85rem",
              }}
            >
              <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
                <input
                  type="text"
                  maxLength={120}
                  value={goalName}
                  onChange={(e) => setGoalName(e.target.value)}
                  placeholder="Emergency Fund Target"
                />
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={creatingGoal || !data.has_enough_data}
                  onClick={handleCreateGoal}
                >
                  {creatingGoal ? "Creating Goal..." : "Create Goal on Bank C"}
                </button>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Emergency Fund Settings</h3>
            </div>
            <form onSubmit={handleSaveSettings}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="ef-target-months">Target Months</label>
                  <input
                    id="ef-target-months"
                    type="number"
                    min="1"
                    max="60"
                    step="1"
                    value={targetMonths}
                    onChange={(e) => setTargetMonths(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="ef-lookback">Expense Lookback (Months)</label>
                  <input
                    id="ef-lookback"
                    type="number"
                    min="1"
                    max="24"
                    step="1"
                    value={lookbackMonths}
                    onChange={(e) => setLookbackMonths(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="ef-manual">Manual Monthly Expense Override (Rs, Optional)</label>
                  <input
                    id="ef-manual"
                    type="text"
                    inputMode="decimal"
                    placeholder="Leave blank to use average"
                    value={manualOverride}
                    onChange={(e) => setManualOverride(e.target.value)}
                  />
                </div>
              </div>

              <div style={{ marginTop: "0.85rem" }}>
                <div style={{ fontSize: "0.88rem", fontWeight: 600, marginBottom: "0.45rem" }}>
                  Accounts Counted Toward Emergency Fund
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.85rem" }}>
                  {accounts.map((acc) => (
                    <label
                      key={acc.id}
                      style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}
                    >
                      <input
                        type="checkbox"
                        checked={selectedAccountIds.includes(acc.id)}
                        onChange={() => toggleAccount(acc.id)}
                      />
                      {acc.name} ({formatINR(acc.current_balance)})
                    </label>
                  ))}
                </div>
              </div>

              <div style={{ marginTop: "0.95rem" }}>
                <button type="submit" className="btn btn-primary" disabled={savingSettings}>
                  {savingSettings ? "Saving..." : "Save Settings"}
                </button>
              </div>
            </form>
          </div>
        </>
      ) : null}
    </div>
  );
}
