import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, ConfirmDialog, EmptyState, Spinner } from "../components/Common.jsx";
import {
  formatINR,
  validateMoneyInput,
  validateWholeNumberInput,
} from "../utils/format.js";

function getLocalTodayISO() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function getDefaultDeadlineISO() {
  const dt = new Date();
  dt.setDate(dt.getDate() + 90);
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, "0");
  const d = String(dt.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function getStatusBadge(trackingStatus) {
  switch (trackingStatus) {
    case "ahead":
      return { label: "Ahead", badgeClass: "badge-ok", fillClass: "progress-fill-ok" };
    case "on_track":
      return { label: "On track", badgeClass: "badge-ok", fillClass: "progress-fill-ok" };
    case "behind":
      return { label: "Behind", badgeClass: "badge-near", fillClass: "progress-fill-behind" };
    case "missed":
      return { label: "Missed", badgeClass: "badge-danger", fillClass: "progress-fill-missed" };
    case "completed":
      return {
        label: "Completed",
        badgeClass: "badge-neutral",
        fillClass: "progress-fill-completed",
      };
    case "cancelled":
    default:
      return {
        label: "Cancelled",
        badgeClass: "badge-neutral",
        fillClass: "progress-fill-completed",
      };
  }
}

export default function GoalsPage() {
  const [goals, setGoals] = useState([]);
  const [accounts, setAccounts] = useState([]);
  const [remindersEnabled, setRemindersEnabled] = useState(true);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  // Form state
  const [editingGoalId, setEditingGoalId] = useState(null);
  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState("");
  const [targetAmount, setTargetAmount] = useState("");
  const [startDate, setStartDate] = useState(getLocalTodayISO);
  const [deadline, setDeadline] = useState(getDefaultDeadlineISO);
  const [priority, setPriority] = useState("1");
  const [submitting, setSubmitting] = useState(false);

  // Action & scheduler job state
  const [actionGoalId, setActionGoalId] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [savingReminderToggle, setSavingReminderToggle] = useState(false);
  const [runningDailyJob, setRunningDailyJob] = useState(false);
  const [jobSummary, setJobSummary] = useState(null);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [goalRows, accRows, settingsData] = await Promise.all([
        api.getGoals(),
        api.getAccounts(),
        api.getSettings(),
      ]);
      setGoals(goalRows);
      setAccounts(accRows);
      setRemindersEnabled(Boolean(settingsData.goal_reminders_enabled));

      if (!accountId && accRows.length > 0) {
        const preferred =
          accRows.find((a) => a.is_active && a.name === "Bank C") ||
          accRows.find((a) => a.is_active) ||
          accRows[0];
        setAccountId(String(preferred.id));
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
    setEditingGoalId(null);
    setName("");
    setTargetAmount("");
    setStartDate(getLocalTodayISO());
    setDeadline(getDefaultDeadlineISO());
    setPriority("1");
    if (accounts.length > 0) {
      const preferred =
        accounts.find((a) => a.is_active && a.name === "Bank C") ||
        accounts.find((a) => a.is_active) ||
        accounts[0];
      setAccountId(String(preferred.id));
    }
  }

  function startEditGoal(goal, overrideDeadline = null) {
    setEditingGoalId(goal.id);
    setName(goal.name);
    setAccountId(String(goal.account_id));
    setTargetAmount(String(goal.target_amount));
    setStartDate(goal.start_date);
    setDeadline(overrideDeadline || goal.deadline);
    setPriority(String(goal.priority));
    setError("");
    setSuccess("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const trimmedName = name.trim();
    if (!trimmedName) {
      setError("Goal name is required.");
      return;
    }

    if (!accountId) {
      setError("Select a bucket account for the goal.");
      return;
    }

    const amountErr = validateMoneyInput(targetAmount, "Target amount");
    if (amountErr) {
      setError(amountErr);
      return;
    }

    if (!startDate || !deadline) {
      setError("Start date and deadline are required.");
      return;
    }

    if (deadline <= startDate) {
      setError("Deadline must be strictly after start date.");
      return;
    }

    if (editingGoalId === null && deadline <= getLocalTodayISO()) {
      setError("Deadline must be in the future when creating a goal.");
      return;
    }

    const prioErr = validateWholeNumberInput(priority, "Priority");
    if (prioErr) {
      setError(prioErr);
      return;
    }
    const prioNum = Number(priority);
    if (prioNum > 100) {
      setError("Priority must be between 1 and 100.");
      return;
    }

    const payload = {
      name: trimmedName,
      account_id: Number(accountId),
      target_amount: targetAmount.trim(),
      start_date: startDate,
      deadline,
      priority: prioNum,
    };

    setSubmitting(true);
    try {
      if (editingGoalId !== null) {
        const updated = await api.updateGoal(editingGoalId, payload);
        setSuccess(`Updated goal '${updated.name}'.`);
      } else {
        const created = await api.createGoal(payload);
        setSuccess(`Created goal '${created.name}'.`);
      }
      resetForm();
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleToggleReminders() {
    setSavingReminderToggle(true);
    setError("");
    setSuccess("");
    try {
      const updated = await api.updateSettings({
        goal_reminders_enabled: !remindersEnabled,
      });
      setRemindersEnabled(Boolean(updated.goal_reminders_enabled));
      setSuccess(
        updated.goal_reminders_enabled
          ? "Daily goal Telegram reminders enabled."
          : "Daily goal Telegram reminders paused (status tracking continues)."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingReminderToggle(false);
    }
  }

  async function handleRunDailyJob() {
    setRunningDailyJob(true);
    setError("");
    setSuccess("");
    setJobSummary(null);
    try {
      const res = await api.runDailyGoalJob();
      setJobSummary(res);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setRunningDailyJob(false);
    }
  }

  async function handleCompleteGoal(goal) {
    setActionGoalId(goal.id);
    setError("");
    setSuccess("");
    try {
      const res = await api.completeGoal(goal.id);
      setSuccess(`Marked '${res.name}' as completed.`);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setActionGoalId(null);
    }
  }

  async function handleCancelGoal(goal) {
    setActionGoalId(goal.id);
    setError("");
    setSuccess("");
    try {
      const res = await api.cancelGoal(goal.id);
      setSuccess(`Marked '${res.name}' as cancelled.`);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setActionGoalId(null);
    }
  }

  async function confirmDeleteGoal() {
    if (!pendingDelete) return;
    setActionGoalId(pendingDelete.id);
    setError("");
    setSuccess("");
    try {
      await api.deleteGoal(pendingDelete.id);
      setSuccess(`Deleted goal '${pendingDelete.name}'.`);
      if (editingGoalId === pendingDelete.id) {
        resetForm();
      }
      setPendingDelete(null);
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setActionGoalId(null);
    }
  }

  const activeAccounts = accounts.filter((a) => a.is_active);
  const selectableAccounts = activeAccounts.length > 0 ? activeAccounts : accounts;

  return (
    <div>
      <div className="section-header">
        <h2>Goals</h2>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
          <button
            type="button"
            className="btn"
            disabled={savingReminderToggle}
            onClick={handleToggleReminders}
          >
            {savingReminderToggle
              ? "Updating..."
              : remindersEnabled
                ? "Goal Reminders: On (Pause)"
                : "Goal Reminders: Off (Enable)"}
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

      {error ? <Banner kind="error">{error}</Banner> : null}
      {success ? <Banner kind="success">{success}</Banner> : null}

      {jobSummary ? (
        <Banner kind={jobSummary.reminders_failed > 0 ? "warning" : "info"}>
          <div>
            <strong>Daily Job Ran ({jobSummary.ran_at_ist})</strong> — Checked{" "}
            {jobSummary.goals_checked} goal(s), auto-completed {jobSummary.completed_count}, marked
            missed {jobSummary.missed_count}, sent {jobSummary.reminders_sent} reminder(s)
            {jobSummary.reminders_failed > 0
              ? `, ${jobSummary.reminders_failed} failed`
              : ""}.
          </div>
          {jobSummary.details?.length ? (
            <ul style={{ margin: "0.4rem 0 0 1.2rem", padding: 0 }}>
              {jobSummary.details.map((line, idx) => (
                <li key={idx}>{line}</li>
              ))}
            </ul>
          ) : null}
        </Banner>
      ) : null}

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            {editingGoalId !== null ? "Edit Goal" : "Create New Goal"}
          </h3>
          {editingGoalId !== null ? (
            <button type="button" className="btn btn-sm" onClick={resetForm} disabled={submitting}>
              Cancel Edit
            </button>
          ) : null}
        </div>

        <form onSubmit={handleSubmit}>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="goal-name">Goal Name</label>
              <input
                id="goal-name"
                type="text"
                maxLength={120}
                placeholder="e.g. 6-Month Emergency Fund"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="goal-account">Bucket (Account)</label>
              <select
                id="goal-account"
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
              >
                {selectableAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.name} ({formatINR(acc.current_balance)})
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="goal-target">Target Amount (Rs)</label>
              <input
                id="goal-target"
                type="text"
                inputMode="decimal"
                placeholder="e.g. 50000.00"
                value={targetAmount}
                onChange={(e) => setTargetAmount(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="goal-start">Start Date</label>
              <input
                id="goal-start"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="goal-deadline">Deadline</label>
              <input
                id="goal-deadline"
                type="date"
                value={deadline}
                onChange={(e) => setDeadline(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="goal-priority">Priority (1 = highest)</label>
              <input
                id="goal-priority"
                type="number"
                min="1"
                max="100"
                step="1"
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
              />
            </div>
          </div>

          <div style={{ marginTop: "0.9rem" }}>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? "Saving..."
                : editingGoalId !== null
                  ? "Save Goal Changes"
                  : "Add Goal"}
            </button>
          </div>
        </form>
      </div>

      {loading ? (
        <Spinner label="Loading goals..." />
      ) : goals.length === 0 ? (
        <EmptyState
          title="No goals yet"
          description="Create a target on any bucket above to track pace, projected completion date, and daily reminders."
        />
      ) : (
        <div className="goals-grid">
          {goals.map((g) => {
            const badge = getStatusBadge(g.tracking_status);
            const pctNum = Math.min(100, Math.max(0, Number(g.progress_pct) || 0));
            const isBusy = actionGoalId === g.id;
            const isFinal = g.status === "completed" || g.status === "cancelled";

            return (
              <div className="card" key={g.id} style={{ marginBottom: 0 }}>
                <div className="card-header" style={{ marginBottom: "0.35rem" }}>
                  <div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
                      <span className="badge badge-neutral">#{g.priority}</span>
                      <h3 className="card-title">{g.name}</h3>
                    </div>
                    <div className="metric-sub" style={{ marginTop: "0.2rem" }}>
                      Bucket: <strong>{g.account_name}</strong>
                    </div>
                  </div>
                  <span className={`badge ${badge.badgeClass}`}>{badge.label}</span>
                </div>

                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontSize: "0.92rem",
                    marginTop: "0.45rem",
                  }}
                >
                  <span>
                    <strong>{formatINR(g.current_amount)}</strong> / {formatINR(g.target_amount)}
                  </span>
                  <span style={{ color: "var(--text-muted)" }}>{g.progress_pct}%</span>
                </div>

                <div
                  className="progress-track"
                  role="progressbar"
                  aria-valuenow={pctNum}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className={`progress-fill ${badge.fillClass}`}
                    style={{ width: `${pctNum}%` }}
                  />
                </div>

                <div style={{ fontSize: "0.86rem", color: "var(--text-muted)", display: "grid", gap: "0.3rem" }}>
                  <div>
                    Remaining: <strong>{formatINR(g.remaining_amount)}</strong> | Deadline:{" "}
                    <strong>{g.deadline}</strong> ({g.days_left} days left)
                  </div>
                  <div>
                    Required:{" "}
                    <strong>{formatINR(g.required_per_month)}</strong>/mo |{" "}
                    {formatINR(g.required_per_week)}/wk | {formatINR(g.required_per_day)}/day
                  </div>
                  <div>
                    90d Pace: <strong>{formatINR(g.actual_pace_per_day)}</strong>/day |{" "}
                    {g.projected_completion_date ? (
                      <>
                        Projected: <strong>{g.projected_completion_date}</strong>
                      </>
                    ) : (
                      <span>
                        Projected: <strong>{g.projected_reason || "Not reachable at current pace"}</strong>
                      </span>
                    )}
                  </div>
                  {g.completed_at_ist ? (
                    <div>Completed at: {g.completed_at_ist}</div>
                  ) : null}
                </div>

                {g.missed_suggestions ? (
                  <div className="alert alert-warning" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
                    <div>
                      <strong>Deadline Missed — Recovery Options:</strong>
                    </div>
                    <div style={{ marginTop: "0.25rem", fontSize: "0.84rem" }}>
                      1. Suggested new deadline:{" "}
                      <strong>{g.missed_suggestions.suggested_new_deadline}</strong>
                      <br />
                      2. Suggested monthly savings:{" "}
                      <strong>
                        {formatINR(g.missed_suggestions.suggested_monthly_amount)}/mo
                      </strong>
                      {g.missed_suggestions.note ? (
                        <div style={{ marginTop: "0.2rem" }}>{g.missed_suggestions.note}</div>
                      ) : null}
                    </div>
                    <div style={{ marginTop: "0.45rem" }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={isBusy}
                        onClick={() =>
                          startEditGoal(g, g.missed_suggestions.suggested_new_deadline)
                        }
                      >
                        Use Suggested Deadline
                      </button>
                    </div>
                  </div>
                ) : null}

                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "0.45rem",
                    marginTop: "0.9rem",
                    paddingTop: "0.75rem",
                    borderTop: "1px solid var(--border)",
                  }}
                >
                  {!isFinal ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={isBusy}
                        onClick={() => startEditGoal(g)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={isBusy}
                        onClick={() => handleCompleteGoal(g)}
                      >
                        {isBusy ? "Working..." : "Complete"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={isBusy}
                        onClick={() => handleCancelGoal(g)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    disabled={isBusy}
                    onClick={() => setPendingDelete(g)}
                  >
                    Delete
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title="Delete Goal"
        message={
          pendingDelete
            ? `Delete goal "${pendingDelete.name}" on ${pendingDelete.account_name}? This will also remove its reminder history.`
            : ""
        }
        confirmLabel={pendingDelete && actionGoalId === pendingDelete.id ? "Deleting..." : "Delete"}
        busy={Boolean(pendingDelete && actionGoalId === pendingDelete.id)}
        onConfirm={confirmDeleteGoal}
        onCancel={() => setPendingDelete(null)}
      />
    </div>
  );
}
