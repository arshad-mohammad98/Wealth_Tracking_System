import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, EmptyState, Spinner } from "../components/Common.jsx";
import {
  formatINR,
  subtractMoney,
  toISODateLocal,
  validateMoneyInput,
} from "../utils/format.js";

const TABS = ["Income", "Expense", "Transfer", "Cash Count"];

export default function AddTransactionPage() {
  const [activeTab, setActiveTab] = useState("Income");
  const [accounts, setAccounts] = useState([]);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const today = toISODateLocal(new Date());
  const [txDate, setTxDate] = useState(today);
  const [accountId, setAccountId] = useState("");
  const [toAccountId, setToAccountId] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");

  const [cashAccountId, setCashAccountId] = useState("");
  const [countedAmount, setCountedAmount] = useState("");

  async function loadOptions() {
    setLoading(true);
    setError("");
    try {
      const [accs, cats] = await Promise.all([api.getAccounts(), api.getCategories()]);
      setAccounts(accs);
      setCategories(cats);

      if (accs.length > 0) {
        setAccountId((prev) => (prev && accs.some((a) => String(a.id) === prev) ? prev : String(accs[0].id)));
        const secondId = accs[1]?.id ?? accs[0].id;
        setToAccountId((prev) =>
          prev && accs.some((a) => String(a.id) === prev) ? prev : String(secondId)
        );
        const cashList = accs.filter((a) => a.type === "cash");
        if (cashList.length > 0) {
          const chosen =
            cashList.find((c) => String(c.id) === cashAccountId) || cashList[0];
          setCashAccountId(String(chosen.id));
          setCountedAmount(String(chosen.current_balance));
        }
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const incomeCategories = categories.filter((c) => c.kind === "income");
  const expenseCategories = categories.filter((c) => c.kind === "expense");
  const cashAccounts = accounts.filter((a) => a.type === "cash");
  const selectedCashAccount = cashAccounts.find((a) => String(a.id) === cashAccountId);

  function switchTab(tab) {
    setActiveTab(tab);
    setError("");
    setSuccess("");
    setCategoryId("");
  }

  function handleCashAccountChange(nextId) {
    setCashAccountId(nextId);
    const found = cashAccounts.find((a) => String(a.id) === nextId);
    if (found) {
      setCountedAmount(String(found.current_balance));
    }
  }

  async function handleSubmitStandard(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const check = validateMoneyInput(amount, { allowZero: false, label: "Amount" });
    if (!check.valid) {
      setError(check.error);
      return;
    }

    const type = activeTab.toLowerCase();
    const payload = {
      date: txDate,
      amount: check.normalized,
      type,
      account_id: Number(accountId),
      to_account_id: type === "transfer" ? Number(toAccountId) : null,
      category_id: type === "transfer" || !categoryId ? null : Number(categoryId),
      note: note.trim() || null,
    };

    setSubmitting(true);
    try {
      await api.createTransaction(payload);
      setAmount("");
      setNote("");
      setSuccess(`${activeTab} of ${formatINR(check.normalized)} recorded.`);
      await loadOptions();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmitCashCount(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    if (!selectedCashAccount) {
      setError("Select a cash account.");
      return;
    }
    const check = validateMoneyInput(countedAmount, {
      allowZero: true,
      label: "Counted amount",
    });
    if (!check.valid) {
      setError(check.error);
      return;
    }

    const diff = subtractMoney(check.normalized, selectedCashAccount.current_balance);
    if (diff.sign === "zero") {
      setSuccess("Counted amount matches the current balance. No adjustment needed.");
      return;
    }

    setSubmitting(true);
    try {
      await api.createTransaction({
        date: txDate,
        amount: diff.absString,
        type: "adjustment",
        direction: diff.sign,
        account_id: selectedCashAccount.id,
        note: note.trim() || "Manual cash count",
      });
      setNote("");
      setSuccess(
        `Adjusted ${selectedCashAccount.name} by ${diff.signedFormatted} to ${formatINR(
          check.normalized
        )}.`
      );
      await loadOptions();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  let cashDiffPreview = null;
  if (activeTab === "Cash Count" && selectedCashAccount) {
    const check = validateMoneyInput(countedAmount, { allowZero: true });
    if (check.valid) {
      cashDiffPreview = subtractMoney(
        check.normalized,
        selectedCashAccount.current_balance
      );
    }
  }

  return (
    <div>
      <div className="section-header">
        <h2>Add Transaction</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      {loading ? (
        <Spinner label="Loading accounts and categories..." />
      ) : accounts.length === 0 ? (
        <EmptyState title="No active accounts" description="Cannot record transactions yet." />
      ) : (
        <div className="card">
          <div className="tabs">
            {TABS.map((t) => (
              <button
                key={t}
                type="button"
                className={`tab-btn ${activeTab === t ? "active" : ""}`}
                onClick={() => switchTab(t)}
              >
                {t}
              </button>
            ))}
          </div>

          {activeTab !== "Cash Count" ? (
            <form onSubmit={handleSubmitStandard}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="tx-date">Date</label>
                  <input
                    id="tx-date"
                    type="date"
                    value={txDate}
                    onChange={(e) => setTxDate(e.target.value)}
                    required
                  />
                </div>

                <div className="field">
                  <label htmlFor="tx-account">
                    {activeTab === "Transfer" ? "From Account" : "Account"}
                  </label>
                  <select
                    id="tx-account"
                    value={accountId}
                    onChange={(e) => setAccountId(e.target.value)}
                  >
                    {accounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {acc.name} ({formatINR(acc.current_balance)})
                      </option>
                    ))}
                  </select>
                </div>

                {activeTab === "Transfer" ? (
                  <div className="field">
                    <label htmlFor="tx-to-account">To Account</label>
                    <select
                      id="tx-to-account"
                      value={toAccountId}
                      onChange={(e) => setToAccountId(e.target.value)}
                    >
                      {accounts.map((acc) => (
                        <option key={acc.id} value={acc.id}>
                          {acc.name} ({formatINR(acc.current_balance)})
                        </option>
                      ))}
                    </select>
                  </div>
                ) : (
                  <div className="field">
                    <label htmlFor="tx-category">Category</label>
                    <select
                      id="tx-category"
                      value={categoryId}
                      onChange={(e) => setCategoryId(e.target.value)}
                    >
                      <option value="">Uncategorized</option>
                      {(activeTab === "Income" ? incomeCategories : expenseCategories).map(
                        (cat) => (
                          <option key={cat.id} value={cat.id}>
                            {cat.name}
                          </option>
                        )
                      )}
                    </select>
                  </div>
                )}

                <div className="field">
                  <label htmlFor="tx-amount">Amount (Rs)</label>
                  <input
                    id="tx-amount"
                    type="text"
                    inputMode="decimal"
                    placeholder="0.00"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    required
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="tx-note">Note (optional)</label>
                <input
                  id="tx-note"
                  type="text"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Optional description"
                />
              </div>

              <button type="submit" className="btn btn-primary" disabled={submitting}>
                {submitting ? "Saving..." : `Record ${activeTab}`}
              </button>
            </form>
          ) : cashAccounts.length === 0 ? (
            <EmptyState
              title="No active cash buckets"
              description="Cash Reserve or Petty Cash accounts are required for cash counts."
            />
          ) : (
            <form onSubmit={handleSubmitCashCount}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="cc-account">Cash Bucket</label>
                  <select
                    id="cc-account"
                    value={cashAccountId}
                    onChange={(e) => handleCashAccountChange(e.target.value)}
                  >
                    {cashAccounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {acc.name} — {acc.purpose}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="cc-date">Count Date</label>
                  <input
                    id="cc-date"
                    type="date"
                    value={txDate}
                    onChange={(e) => setTxDate(e.target.value)}
                    required
                  />
                </div>

                <div className="field">
                  <label htmlFor="cc-counted">Counted Amount (Rs)</label>
                  <input
                    id="cc-counted"
                    type="text"
                    inputMode="decimal"
                    value={countedAmount}
                    onChange={(e) => setCountedAmount(e.target.value)}
                    required
                  />
                </div>
              </div>

              {selectedCashAccount ? (
                <div className="alert alert-info">
                  <div>
                    <strong>Recorded Balance:</strong>{" "}
                    {formatINR(selectedCashAccount.current_balance)}
                  </div>
                  <div style={{ marginTop: "0.25rem" }}>
                    <strong>Difference to Adjust:</strong>{" "}
                    {cashDiffPreview
                      ? `${cashDiffPreview.signedFormatted} (${cashDiffPreview.sign})`
                      : "Enter a valid non-negative amount (max 2 decimals)"}
                  </div>
                </div>
              ) : null}

              <div className="field">
                <label htmlFor="cc-note">Note (optional)</label>
                <input
                  id="cc-note"
                  type="text"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Manual cash count reconciliation"
                />
              </div>

              <button type="submit" className="btn btn-primary" disabled={submitting}>
                {submitting ? "Saving..." : "Record Cash Count Adjustment"}
              </button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
