import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, ConfirmDialog, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR, validateMoneyInput, validateWholeNumberInput } from "../utils/format.js";

const WEEKDAYS = [
  { value: 0, label: "Monday" },
  { value: 1, label: "Tuesday" },
  { value: 2, label: "Wednesday" },
  { value: 3, label: "Thursday" },
  { value: 4, label: "Friday" },
  { value: 5, label: "Saturday" },
  { value: 6, label: "Sunday" },
];

function getLocalTodayISO() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function getWeekdayLabel(dayNum) {
  const match = WEEKDAYS.find((w) => w.value === dayNum);
  return match ? match.label : String(dayNum);
}

export default function RecurringPage() {
  const [schedules, setSchedules] = useState([]);
  const [occurrences, setOccurrences] = useState([]);
  const [accounts, setAccounts] = useState([]);
  const [remindersEnabled, setRemindersEnabled] = useState(true);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  // Add/Edit schedule form
  const [editingId, setEditingId] = useState(null);
  const [name, setName] = useState("");
  const [fromAccountId, setFromAccountId] = useState("");
  const [toAccountId, setToAccountId] = useState("");
  const [amount, setAmount] = useState("");
  const [frequency, setFrequency] = useState("monthly");
  const [dayOfMonth, setDayOfMonth] = useState("1");
  const [weekday, setWeekday] = useState("0");
  const [startDate, setStartDate] = useState(getLocalTodayISO);
  const [endDate, setEndDate] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  // Per-occurrence Mark Done inputs: { [occId]: { amount, date } }
  const [doneDrafts, setDoneDrafts] = useState({});
  const [busyOccId, setBusyOccId] = useState(null);

  // Schedule delete / toggles / daily job
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [savingToggle, setSavingToggle] = useState(false);
  const [runningDailyJob, setRunningDailyJob] = useState(false);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [schedRows, occRows, accRows, settingsData] = await Promise.all([
        api.getRecurring(),
        api.getRecurringOccurrences(),
        api.getAccounts(),
        api.getSettings(),
      ]);
      setSchedules(schedRows);
      setOccurrences(occRows);
      setAccounts(accRows);
      setRemindersEnabled(Boolean(settingsData.recurring_reminders_enabled));

      const todayStr = getLocalTodayISO();
      setDoneDrafts((prev) => {
        const next = { ...prev };
        for (const occ of occRows) {
          if (!next[occ.id]) {
            next[occ.id] = {
              amount: String(occ.scheduled_amount),
              date: occ.due_date <= todayStr ? todayStr : occ.due_date,
            };
          }
        }
        return next;
      });

      const active = accRows.filter((a) => a.is_active);
      const pool = active.length > 0 ? active : accRows;
      if (!fromAccountId && pool.length > 0) {
        setFromAccountId(String(pool[0].id));
      }
      if (!toAccountId && pool.length > 1) {
        const alt = pool.find((a) => String(a.id) !== (fromAccountId || String(pool[0].id)));
        if (alt) setToAccountId(String(alt.id));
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

  function resetForm() {
    setEditingId(null);
    setName("");
    setAmount("");
    setFrequency("monthly");
    setDayOfMonth("1");
    setWeekday("0");
    setStartDate(getLocalTodayISO());
    setEndDate("");
    setIsActive(true);
    const active = accounts.filter((a) => a.is_active);
    const pool = active.length > 0 ? active : accounts;
    if (pool.length > 0) setFromAccountId(String(pool[0].id));
    if (pool.length > 1) setToAccountId(String(pool[1].id));
  }

  function startEditSchedule(rec) {
    setEditingId(rec.id);
    setName(rec.name);
    setFromAccountId(String(rec.from_account_id));
    setToAccountId(String(rec.to_account_id));
    setAmount(String(rec.amount));
    setFrequency(rec.frequency);
    setDayOfMonth(rec.day_of_month !== null ? String(rec.day_of_month) : "1");
    setWeekday(rec.weekday !== null ? String(rec.weekday) : "0");
    setStartDate(rec.start_date);
    setEndDate(rec.end_date || "");
    setIsActive(Boolean(rec.is_active));
    setError("");
    setSuccess("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function updateDoneDraft(occId, field, value) {
    setDoneDrafts((prev) => ({
      ...prev,
      [occId]: {
        ...(prev[occId] || { amount: "", date: getLocalTodayISO() }),
        [field]: value,
      },
    }));
  }

  async function handleSubmitSchedule(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const trimmed = name.trim();
    if (!trimmed) {
      setError("Schedule name is required.");
      return;
    }
    if (!fromAccountId || !toAccountId) {
      setError("Select both source and destination accounts.");
      return;
    }
    if (fromAccountId === toAccountId) {
      setError("From and to accounts must be different.");
      return;
    }

    const amtErr = validateMoneyInput(amount, "Amount");
    if (amtErr) {
      setError(amtErr);
      return;
    }

    if (!startDate) {
      setError("Start date is required.");
      return;
    }
    if (endDate && endDate < startDate) {
      setError("End date cannot be before start date.");
      return;
    }

    let payloadDay = null;
    let payloadWeekday = null;
    if (frequency === "monthly") {
      const domErr = validateWholeNumberInput(dayOfMonth, "Day of month");
      if (domErr) {
        setError(domErr);
        return;
      }
      const domNum = Number(dayOfMonth);
      if (domNum < 1 || domNum > 28) {
        setError("Day of month must be between 1 and 28.");
        return;
      }
      payloadDay = domNum;
    } else {
      payloadWeekday = Number(weekday);
    }

    const payload = {
      name: trimmed,
      from_account_id: Number(fromAccountId),
      to_account_id: Number(toAccountId),
      amount: amount.trim(),
      frequency,
      day_of_month: payloadDay,
      weekday: payloadWeekday,
      start_date: startDate,
      end_date: endDate || null,
      is_active: isActive,
    };

    setSubmitting(true);
    try {
      if (editingId !== null) {
        const updated = await api.updateRecurring(editingId, payload);
        setSuccess(`Updated recurring schedule '${updated.name}'.`);
      } else {
        const created = await api.createRecurring(payload);
        setSuccess(`Created recurring schedule '${created.name}'.`);
      }
      resetForm();
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function confirmDeleteSchedule() {
    if (!pendingDelete) return;
    setDeleting(true);
    setError("");
    setSuccess("");
    try {
      await api.deleteRecurring(pendingDelete.id);
      setSuccess(
        `Deleted schedule '${pendingDelete.name}' and its pending future occurrences.`
      );
      if (editingId === pendingDelete.id) resetForm();
      setPendingDelete(null);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setDeleting(false);
    }
  }

  async function handleMarkDone(occ) {
    setError("");
    setSuccess("");
    const draft = doneDrafts[occ.id] || {
      amount: String(occ.scheduled_amount),
      date: getLocalTodayISO(),
    };
    const amtErr = validateMoneyInput(draft.amount, "Transfer amount");
    if (amtErr) {
      setError(amtErr);
      return;
    }
    if (!draft.date) {
      setError("Transfer date is required.");
      return;
    }

    setBusyOccId(occ.id);
    try {
      const res = await api.markRecurringDone(occ.id, {
        amount: draft.amount.trim(),
        date: draft.date,
      });
      setSuccess(
        `Recorded transfer for '${res.name}' (${formatINR(res.actual_amount || res.scheduled_amount)}) on ${res.transaction_date}.`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyOccId(null);
    }
  }

  async function handleSkip(occ) {
    setError("");
    setSuccess("");
    setBusyOccId(occ.id);
    try {
      const res = await api.skipRecurringOccurrence(occ.id);
      setSuccess(`Skipped '${res.name}' due ${res.due_date}. No transaction was created.`);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyOccId(null);
    }
  }

  async function handleToggleReminders() {
    setSavingToggle(true);
    setError("");
    setSuccess("");
    try {
      const updated = await api.updateSettings({
        recurring_reminders_enabled: !remindersEnabled,
      });
      setRemindersEnabled(Boolean(updated.recurring_reminders_enabled));
      setSuccess(
        updated.recurring_reminders_enabled
          ? "Daily recurring transfer Telegram reminders enabled."
          : "Daily recurring transfer Telegram reminders paused."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingToggle(false);
    }
  }

  async function handleRunDailyJob() {
    setRunningDailyJob(true);
    setError("");
    setSuccess("");
    try {
      const res = await api.runDailyGoalJob();
      setSuccess(
        `Daily check (${res.ran_at_ist}): generated ${res.recurring_generated} occurrence(s), sent ${res.recurring_reminders_sent} recurring reminder(s).`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setRunningDailyJob(false);
    }
  }

  const todayISO = getLocalTodayISO();
  const activeAccounts = accounts.filter((a) => a.is_active);
  const selectableAccounts = activeAccounts.length > 0 ? activeAccounts : accounts;
  const dueOccurrences = occurrences.filter((o) => o.status === "pending");
  const resolvedOccurrences = occurrences
    .filter((o) => o.status !== "pending")
    .slice()
    .reverse();

  return (
    <div>
      <div className="section-header">
        <h2>Recurring Transfer Reminders</h2>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
          <button
            type="button"
            className="btn"
            disabled={savingToggle}
            onClick={handleToggleReminders}
          >
            {savingToggle
              ? "Updating..."
              : remindersEnabled
                ? "Recurring Reminders: On (Pause)"
                : "Recurring Reminders: Off (Enable)"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={runningDailyJob}
            onClick={handleRunDailyJob}
          >
            {runningDailyJob ? "Running Daily Job..." : "Run Daily Job Now"}
          </button>
        </div>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Due now (Pending Confirmations)</h3>
          <span className="badge badge-neutral">{dueOccurrences.length} pending</span>
        </div>

        {loading ? (
          <Spinner label="Loading pending recurring transfers..." />
        ) : dueOccurrences.length === 0 ? (
          <EmptyState
            title="No pending recurring transfers"
            description="Pending occurrences due in the next 35 days appear here for manual confirmation."
          />
        ) : (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            {dueOccurrences.map((occ) => {
              const draft = doneDrafts[occ.id] || {
                amount: String(occ.scheduled_amount),
                date: occ.due_date <= todayISO ? todayISO : occ.due_date,
              };
              const isBusy = busyOccId === occ.id;
              return (
                <div
                  key={occ.id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "8px",
                    padding: "0.85rem",
                    background: "var(--surface-alt)",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      justifyContent: "space-between",
                      gap: "0.5rem",
                      marginBottom: "0.65rem",
                    }}
                  >
                    <div>
                      <strong>{occ.name}</strong>{" "}
                      <span style={{ color: "var(--text-muted)", fontSize: "0.9rem" }}>
                        ({occ.from_account_name} → {occ.to_account_name})
                      </span>
                    </div>
                    <div style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                      <span>Due: <strong>{occ.due_date}</strong></span>
                      {occ.is_overdue ? (
                        <span className="badge badge-danger">Overdue</span>
                      ) : occ.days_until_due === 0 ? (
                        <span className="badge badge-near">Due Today</span>
                      ) : (
                        <span className="badge badge-neutral">In {occ.days_until_due}d</span>
                      )}
                    </div>
                  </div>

                  <div className="form-grid" style={{ alignItems: "end" }}>
                    <div className="field">
                      <label htmlFor={`occ-amt-${occ.id}`}>Amount (Rs)</label>
                      <input
                        id={`occ-amt-${occ.id}`}
                        type="text"
                        inputMode="decimal"
                        value={draft.amount}
                        disabled={isBusy}
                        onChange={(e) => updateDoneDraft(occ.id, "amount", e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor={`occ-date-${occ.id}`}>Transfer Date</label>
                      <input
                        id={`occ-date-${occ.id}`}
                        type="date"
                        value={draft.date}
                        disabled={isBusy}
                        onChange={(e) => updateDoneDraft(occ.id, "date", e.target.value)}
                      />
                    </div>
                    <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={isBusy}
                        onClick={() => handleMarkDone(occ)}
                      >
                        {isBusy ? "Saving..." : "Mark done"}
                      </button>
                      <button
                        type="button"
                        className="btn"
                        disabled={isBusy}
                        onClick={() => handleSkip(occ)}
                      >
                        Skip
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            {editingId !== null ? "Edit Recurring Schedule" : "Add Recurring Schedule"}
          </h3>
          {editingId !== null ? (
            <button type="button" className="btn btn-sm" onClick={resetForm} disabled={submitting}>
              Cancel Edit
            </button>
          ) : null}
        </div>

        <form onSubmit={handleSubmitSchedule}>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="rec-name">Name</label>
              <input
                id="rec-name"
                type="text"
                maxLength={120}
                placeholder="e.g. Monthly SIP Transfer"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="rec-from">From Account</label>
              <select
                id="rec-from"
                value={fromAccountId}
                onChange={(e) => setFromAccountId(e.target.value)}
              >
                {selectableAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.name} ({formatINR(acc.current_balance)})
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="rec-to">To Account</label>
              <select
                id="rec-to"
                value={toAccountId}
                onChange={(e) => setToAccountId(e.target.value)}
              >
                {selectableAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.name} ({formatINR(acc.current_balance)})
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="rec-amount">Amount (Rs)</label>
              <input
                id="rec-amount"
                type="text"
                inputMode="decimal"
                placeholder="e.g. 3000.00"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="rec-freq">Frequency</label>
              <select
                id="rec-freq"
                value={frequency}
                onChange={(e) => setFrequency(e.target.value)}
              >
                <option value="monthly">Monthly</option>
                <option value="weekly">Weekly</option>
              </select>
            </div>

            {frequency === "monthly" ? (
              <div className="field">
                <label htmlFor="rec-dom">Day of Month (1–28)</label>
                <input
                  id="rec-dom"
                  type="number"
                  min="1"
                  max="28"
                  step="1"
                  value={dayOfMonth}
                  onChange={(e) => setDayOfMonth(e.target.value)}
                />
              </div>
            ) : (
              <div className="field">
                <label htmlFor="rec-weekday">Weekday</label>
                <select
                  id="rec-weekday"
                  value={weekday}
                  onChange={(e) => setWeekday(e.target.value)}
                >
                  {WEEKDAYS.map((w) => (
                    <option key={w.value} value={w.value}>
                      {w.label}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="field">
              <label htmlFor="rec-start">Start Date</label>
              <input
                id="rec-start"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="rec-end">End Date (Optional)</label>
              <input
                id="rec-end"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
            </div>

            <div className="field" style={{ justifyContent: "flex-end" }}>
              <label htmlFor="rec-active" style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  id="rec-active"
                  type="checkbox"
                  checked={isActive}
                  onChange={(e) => setIsActive(e.target.checked)}
                />
                Active schedule
              </label>
            </div>
          </div>

          <div style={{ marginTop: "0.9rem" }}>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? "Saving..."
                : editingId !== null
                  ? "Save Schedule"
                  : "Add Recurring Schedule"}
            </button>
          </div>
        </form>
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Configured Schedules</h3>
        </div>
        {loading ? (
          <Spinner label="Loading schedules..." />
        ) : schedules.length === 0 ? (
          <EmptyState
            title="No recurring transfer schedules"
            description="Create a monthly or weekly transfer reminder above. No money moves automatically."
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Route</th>
                  <th>Amount</th>
                  <th>Schedule</th>
                  <th>Next Due</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {schedules.map((rec) => (
                  <tr key={rec.id}>
                    <td>
                      <strong>{rec.name}</strong>
                    </td>
                    <td>
                      {rec.from_account_name} → {rec.to_account_name}
                    </td>
                    <td>{formatINR(rec.amount)}</td>
                    <td>
                      {rec.frequency === "monthly"
                        ? `Monthly (Day ${rec.day_of_month})`
                        : `Weekly (${getWeekdayLabel(rec.weekday)})`}
                    </td>
                    <td>{rec.next_due_date || "—"}</td>
                    <td>
                      <span className={`badge ${rec.is_active ? "badge-ok" : "badge-neutral"}`}>
                        {rec.is_active ? "Active" : "Paused"}
                      </span>
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: "0.4rem" }}>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => startEditSchedule(rec)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => setPendingDelete(rec)}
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

      {resolvedOccurrences.length > 0 ? (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Recent Confirmed &amp; Skipped Occurrences</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Due Date</th>
                  <th>Name</th>
                  <th>Route</th>
                  <th>Amount</th>
                  <th>Status</th>
                  <th>Transaction ID</th>
                </tr>
              </thead>
              <tbody>
                {resolvedOccurrences.slice(0, 20).map((occ) => (
                  <tr key={occ.id}>
                    <td>{occ.due_date}</td>
                    <td>{occ.name}</td>
                    <td>
                      {occ.from_account_name} → {occ.to_account_name}
                    </td>
                    <td>
                      {occ.actual_amount
                        ? formatINR(occ.actual_amount)
                        : formatINR(occ.scheduled_amount)}
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          occ.status === "done" ? "badge-ok" : "badge-neutral"
                        }`}
                      >
                        {occ.status}
                      </span>
                    </td>
                    <td>{occ.transaction_id ? `#${occ.transaction_id}` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title="Delete Recurring Schedule"
        message={
          pendingDelete
            ? `Delete recurring schedule "${pendingDelete.name}"? Only pending future occurrences will be removed; done occurrences stay intact.`
            : ""
        }
        confirmLabel={deleting ? "Deleting..." : "Delete"}
        busy={deleting}
        onConfirm={confirmDeleteSchedule}
        onCancel={() => setPendingDelete(null)}
      />
    </div>
  );
}
