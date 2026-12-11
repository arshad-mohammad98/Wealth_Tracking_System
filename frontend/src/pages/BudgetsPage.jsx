import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, ConfirmDialog, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR, validateMoneyInput } from "../utils/format.js";

function getLocalMonthYYYYMM() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  return `${y}-${m}`;
}

function budgetStyleForStatus(status) {
  if (status === "OVER") {
    return { badge: "badge-danger", fill: "progress-fill-missed" };
  }
  if (status === "WARNING") {
    return { badge: "badge-near", fill: "progress-fill-behind" };
  }
  return { badge: "badge-ok", fill: "progress-fill-ok" };
}

export default function BudgetsPage() {
  const [month, setMonth] = useState(getLocalMonthYYYYMM);
  const [categories, setCategories] = useState([]);
  const [accounts, setAccounts] = useState([]);
  const [budgets, setBudgets] = useState([]);
  const [statuses, setStatuses] = useState([]);
  const [balanceAlerts, setBalanceAlerts] = useState([]);
  const [budgetAlertsEnabled, setBudgetAlertsEnabled] = useState(true);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  // Category budget form state
  const [editingBudgetId, setEditingBudgetId] = useState(null);
  const [selectedCategoryId, setSelectedCategoryId] = useState("");
  const [monthlyLimit, setMonthlyLimit] = useState("");
  const [budgetActive, setBudgetActive] = useState(true);
  const [savingBudget, setSavingBudget] = useState(false);

  // Low-balance alert form state
  const [editingAlertId, setEditingAlertId] = useState(null);
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [minBalance, setMinBalance] = useState("");
  const [alertActive, setAlertActive] = useState(true);
  const [savingAlert, setSavingAlert] = useState(false);

  // Toggles & deletion dialogs
  const [togglingAlerts, setTogglingAlerts] = useState(false);
  const [pendingDeleteBudget, setPendingDeleteBudget] = useState(null);
  const [pendingDeleteAlert, setPendingDeleteAlert] = useState(null);
  const [deleting, setDeleting] = useState(false);

  async function loadAll(targetMonth = month) {
    setLoading(true);
    setError("");
    try {
      const [catRows, accRows, budgetRows, statusRows, balAlertRows, settingsData] =
        await Promise.all([
          api.getCategories("expense"),
          api.getAccounts(),
          api.getBudgets(),
          api.getBudgetsStatus(targetMonth),
          api.getBalanceAlerts(),
          api.getSettings(),
        ]);

      setCategories(catRows);
      setAccounts(accRows);
      setBudgets(budgetRows);
      setStatuses(statusRows);
      setBalanceAlerts(balAlertRows);
      setBudgetAlertsEnabled(Boolean(settingsData.budget_alerts_enabled));

      if (!selectedCategoryId && catRows.length > 0) {
        setSelectedCategoryId(String(catRows[0].id));
      }
      if (!selectedAccountId && accRows.length > 0) {
        const preferred = accRows.find((a) => a.name === "Bank B") || accRows[0];
        setSelectedAccountId(String(preferred.id));
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll(month);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [month]);

  function resetBudgetForm() {
    setEditingBudgetId(null);
    setMonthlyLimit("");
    setBudgetActive(true);
    if (categories.length > 0) {
      setSelectedCategoryId(String(categories[0].id));
    }
  }

  function startEditBudget(b) {
    setEditingBudgetId(b.id);
    setSelectedCategoryId(String(b.category_id));
    setMonthlyLimit(String(b.monthly_limit));
    setBudgetActive(Boolean(b.is_active));
    setError("");
    setSuccess("");
  }

  function resetAlertForm() {
    setEditingAlertId(null);
    setMinBalance("");
    setAlertActive(true);
    if (accounts.length > 0) {
      const preferred = accounts.find((a) => a.name === "Bank B") || accounts[0];
      setSelectedAccountId(String(preferred.id));
    }
  }

  function startEditAlert(alert) {
    setEditingAlertId(alert.id);
    setSelectedAccountId(String(alert.account_id));
    setMinBalance(String(alert.min_balance));
    setAlertActive(Boolean(alert.is_active));
    setError("");
    setSuccess("");
  }

  async function handleSaveBudget(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    if (!selectedCategoryId) {
      setError("Select an expense category.");
      return;
    }

    const limitCheck = validateMoneyInput(monthlyLimit, { label: "Monthly limit" });
    if (!limitCheck.valid) {
      setError(limitCheck.error);
      return;
    }

    setSavingBudget(true);
    try {
      if (editingBudgetId !== null) {
        const updated = await api.updateBudget(editingBudgetId, {
          monthly_limit: limitCheck.normalized,
          is_active: budgetActive,
        });
        setSuccess(`Updated budget for '${updated.category_name}'.`);
      } else {
        const existing = budgets.find(
          (b) => String(b.category_id) === String(selectedCategoryId)
        );
        if (existing) {
          const updated = await api.updateBudget(existing.id, {
            monthly_limit: limitCheck.normalized,
            is_active: budgetActive,
          });
          setSuccess(`Updated budget for '${updated.category_name}'.`);
        } else {
          const created = await api.createBudget({
            category_id: Number(selectedCategoryId),
            monthly_limit: limitCheck.normalized,
            is_active: budgetActive,
          });
          setSuccess(`Created budget for '${created.category_name}'.`);
        }
      }
      resetBudgetForm();
      await loadAll(month);
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingBudget(false);
    }
  }

  async function handleSaveBalanceAlert(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    if (!selectedAccountId) {
      setError("Select a bucket account.");
      return;
    }

    const minCheck = validateMoneyInput(minBalance, {
      allowZero: true,
      label: "Minimum balance",
    });
    if (!minCheck.valid) {
      setError(minCheck.error);
      return;
    }

    setSavingAlert(true);
    try {
      if (editingAlertId !== null) {
        const updated = await api.updateBalanceAlert(editingAlertId, {
          min_balance: minCheck.normalized,
          is_active: alertActive,
        });
        setSuccess(`Updated low-balance alert for '${updated.account_name}'.`);
      } else {
        const existing = balanceAlerts.find(
          (a) => String(a.account_id) === String(selectedAccountId)
        );
        if (existing) {
          const updated = await api.updateBalanceAlert(existing.id, {
            min_balance: minCheck.normalized,
            is_active: alertActive,
          });
          setSuccess(`Updated low-balance alert for '${updated.account_name}'.`);
        } else {
          const created = await api.createBalanceAlert({
            account_id: Number(selectedAccountId),
            min_balance: minCheck.normalized,
            is_active: alertActive,
          });
          setSuccess(`Configured low-balance alert for '${created.account_name}'.`);
        }
      }
      resetAlertForm();
      await loadAll(month);
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingAlert(false);
    }
  }

  async function handleToggleBudgetAlerts() {
    setTogglingAlerts(true);
    setError("");
    setSuccess("");
    try {
      const updated = await api.updateSettings({
        budget_alerts_enabled: !budgetAlertsEnabled,
      });
      setBudgetAlertsEnabled(Boolean(updated.budget_alerts_enabled));
      setSuccess(
        updated.budget_alerts_enabled
          ? "Category budget Telegram alerts enabled."
          : "Category budget Telegram alerts paused."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setTogglingAlerts(false);
    }
  }

  async function confirmDeleteBudget() {
    if (!pendingDeleteBudget) return;
    setDeleting(true);
    setError("");
    setSuccess("");
    try {
      await api.deleteBudget(pendingDeleteBudget.budget_id || pendingDeleteBudget.id);
      setSuccess(`Deleted budget for '${pendingDeleteBudget.category_name}'.`);
      if (editingBudgetId === (pendingDeleteBudget.budget_id || pendingDeleteBudget.id)) {
        resetBudgetForm();
      }
      setPendingDeleteBudget(null);
      await loadAll(month);
    } catch (err) {
      setError(err.message);
    } finally {
      setDeleting(false);
    }
  }

  async function confirmDeleteAlert() {
    if (!pendingDeleteAlert) return;
    setDeleting(true);
    setError("");
    setSuccess("");
    try {
      await api.deleteBalanceAlert(pendingDeleteAlert.id);
      setSuccess(`Removed low-balance alert for '${pendingDeleteAlert.account_name}'.`);
      if (editingAlertId === pendingDeleteAlert.id) resetAlertForm();
      setPendingDeleteAlert(null);
      await loadAll(month);
    } catch (err) {
      setError(err.message);
    } finally {
      setDeleting(false);
    }
  }

  const inactiveBudgets = budgets.filter((b) => !b.is_active);
  const activeAccounts = accounts.filter((a) => a.is_active);
  const selectableAccounts = activeAccounts.length > 0 ? activeAccounts : accounts;

  return (
    <div>
      <div className="section-header">
        <h2>Budgets &amp; Low-Balance Alerts</h2>
        <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
          <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
            <label htmlFor="budget-month" style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
              Month:
            </label>
            <input
              id="budget-month"
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
            />
          </div>
          <button
            type="button"
            className="btn"
            disabled={togglingAlerts}
            onClick={handleToggleBudgetAlerts}
          >
            {togglingAlerts
              ? "Updating..."
              : budgetAlertsEnabled
                ? "Budget Alerts: On (Pause)"
                : "Budget Alerts: Off (Enable)"}
          </button>
        </div>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            {editingBudgetId !== null ? "Edit Category Budget" : "Set Category Monthly Limit"}
          </h3>
          {editingBudgetId !== null ? (
            <button type="button" className="btn btn-sm" onClick={resetBudgetForm} disabled={savingBudget}>
              Cancel Edit
            </button>
          ) : null}
        </div>
        <form onSubmit={handleSaveBudget}>
          <div className="form-grid" style={{ alignItems: "end" }}>
            <div className="field">
              <label htmlFor="budget-cat">Expense Category</label>
              <select
                id="budget-cat"
                value={selectedCategoryId}
                disabled={editingBudgetId !== null}
                onChange={(e) => setSelectedCategoryId(e.target.value)}
              >
                {categories.map((cat) => (
                  <option key={cat.id} value={cat.id}>
                    {cat.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="budget-limit">Monthly Limit (Rs)</label>
              <input
                id="budget-limit"
                type="text"
                inputMode="decimal"
                placeholder="e.g. 5000.00"
                value={monthlyLimit}
                onChange={(e) => setMonthlyLimit(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="budget-active" style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  id="budget-active"
                  type="checkbox"
                  checked={budgetActive}
                  onChange={(e) => setBudgetActive(e.target.checked)}
                />
                Active
              </label>
            </div>
            <div>
              <button type="submit" className="btn btn-primary" disabled={savingBudget}>
                {savingBudget ? "Saving..." : editingBudgetId !== null ? "Save Budget" : "Set Budget"}
              </button>
            </div>
          </div>
        </form>
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Monthly Budget Progress ({month})</h3>
        </div>
        {loading ? (
          <Spinner label="Loading category budgets..." />
        ) : statuses.length === 0 ? (
          <EmptyState
            title="No active category budgets"
            description="Set a monthly spending limit above to track category progress (WARNING at 80%, OVER at 100%)."
          />
        ) : (
          <div className="goals-grid">
            {statuses.map((item) => {
              const style = budgetStyleForStatus(item.status);
              const pctClamped = Math.min(100, Math.max(0, Number(item.pct_used) || 0));
              const matchingBudget = budgets.find((b) => b.id === item.budget_id);
              return (
                <div
                  key={item.budget_id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "8px",
                    padding: "0.85rem",
                    background: "var(--surface-alt)",
                  }}
                >
                  <div className="card-header" style={{ marginBottom: "0.35rem" }}>
                    <strong>{item.category_name}</strong>
                    <span className={`badge ${style.badge}`}>
                      {item.status} ({item.pct_used}%)
                    </span>
                  </div>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: "0.9rem",
                    }}
                  >
                    <span>
                      Spent: <strong>{formatINR(item.spent)}</strong>
                    </span>
                    <span>Limit: {formatINR(item.monthly_limit)}</span>
                  </div>
                  <div
                    className="progress-track"
                    role="progressbar"
                    aria-valuenow={pctClamped}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <div
                      className={`progress-fill ${style.fill}`}
                      style={{ width: `${pctClamped}%` }}
                    />
                  </div>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      fontSize: "0.85rem",
                      color: "var(--text-muted)",
                    }}
                  >
                    <span>Remaining: {formatINR(item.remaining)}</span>
                    <div style={{ display: "flex", gap: "0.4rem" }}>
                      {matchingBudget ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => startEditBudget(matchingBudget)}
                        >
                          Edit
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() => setPendingDeleteBudget(item)}
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {inactiveBudgets.length > 0 ? (
          <div style={{ marginTop: "1rem", fontSize: "0.88rem", color: "var(--text-muted)" }}>
            <strong>Paused Budgets:</strong>{" "}
            {inactiveBudgets.map((b) => (
              <span key={b.id} style={{ marginRight: "0.75rem" }}>
                {b.category_name} ({formatINR(b.monthly_limit)}){" "}
                <button type="button" className="btn btn-sm" onClick={() => startEditBudget(b)}>
                  Edit
                </button>
              </span>
            ))}
          </div>
        ) : null}
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Low-Balance Alerts Per Bucket</h3>
          {editingAlertId !== null ? (
            <button type="button" className="btn btn-sm" onClick={resetAlertForm} disabled={savingAlert}>
              Cancel Edit
            </button>
          ) : null}
        </div>
        <form onSubmit={handleSaveBalanceAlert} style={{ marginBottom: "1rem" }}>
          <div className="form-grid" style={{ alignItems: "end" }}>
            <div className="field">
              <label htmlFor="bal-account">Bucket</label>
              <select
                id="bal-account"
                value={selectedAccountId}
                disabled={editingAlertId !== null}
                onChange={(e) => setSelectedAccountId(e.target.value)}
              >
                {selectableAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.name} ({formatINR(acc.current_balance)})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="bal-min">Minimum Balance Threshold (Rs)</label>
              <input
                id="bal-min"
                type="text"
                inputMode="decimal"
                placeholder="e.g. 2000.00"
                value={minBalance}
                onChange={(e) => setMinBalance(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="bal-active" style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  id="bal-active"
                  type="checkbox"
                  checked={alertActive}
                  onChange={(e) => setAlertActive(e.target.checked)}
                />
                Active (24h cooldown)
              </label>
            </div>
            <div>
              <button type="submit" className="btn btn-primary" disabled={savingAlert}>
                {savingAlert
                  ? "Saving..."
                  : editingAlertId !== null
                    ? "Save Alert"
                    : "Save Low-Balance Alert"}
              </button>
            </div>
          </div>
        </form>

        {loading ? (
          <Spinner label="Loading balance alerts..." />
        ) : balanceAlerts.length === 0 ? (
          <EmptyState
            title="No low-balance alerts configured"
            description="Set a minimum balance threshold on any bucket above to get a Telegram alert when balance falls below it."
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Bucket</th>
                  <th>Current Balance</th>
                  <th>Min Threshold</th>
                  <th>Status</th>
                  <th>Last Alerted</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {balanceAlerts.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <strong>{a.account_name}</strong>
                    </td>
                    <td>{formatINR(a.current_balance)}</td>
                    <td>{formatINR(a.min_balance)}</td>
                    <td>
                      {!a.is_active ? (
                        <span className="badge badge-neutral">Paused</span>
                      ) : a.is_below_min ? (
                        <span className="badge badge-danger">BELOW MIN</span>
                      ) : (
                        <span className="badge badge-ok">OK</span>
                      )}
                    </td>
                    <td>{a.last_alerted_at_ist || "—"}</td>
                    <td>
                      <div style={{ display: "flex", gap: "0.4rem" }}>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => startEditAlert(a)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => setPendingDeleteAlert(a)}
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(pendingDeleteBudget)}
        title="Delete Category Budget"
        message={
          pendingDeleteBudget
            ? `Remove the monthly budget for "${pendingDeleteBudget.category_name}"?`
            : ""
        }
        confirmLabel={deleting ? "Deleting..." : "Delete"}
        busy={deleting}
        onConfirm={confirmDeleteBudget}
        onCancel={() => setPendingDeleteBudget(null)}
      />

      <ConfirmDialog
        open={Boolean(pendingDeleteAlert)}
        title="Delete Low-Balance Alert"
        message={
          pendingDeleteAlert
            ? `Remove the low-balance alert for "${pendingDeleteAlert.account_name}"?`
            : ""
        }
        confirmLabel={deleting ? "Deleting..." : "Delete"}
        busy={deleting}
        onConfirm={confirmDeleteAlert}
        onCancel={() => setPendingDeleteAlert(null)}
      />
    </div>
  );
}
