import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, ConfirmDialog, EmptyState, Spinner } from "../components/Common.jsx";
import { formatINR } from "../utils/format.js";

function formatTxAmount(tx) {
  const formatted = formatINR(tx.amount);
  if (tx.type === "income") return `+${formatted}`;
  if (tx.type === "expense") return `-${formatted}`;
  if (tx.type === "adjustment") {
    return `${tx.direction === "plus" ? "+" : "-"}${formatted}`;
  }
  return formatted;
}

export default function HistoryPage() {
  const [accounts, setAccounts] = useState([]);
  const [categories, setCategories] = useState([]);
  const [transactions, setTransactions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [accountId, setAccountId] = useState("");
  const [type, setType] = useState("");
  const [categoryId, setCategoryId] = useState("");

  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [accs, cats, txs] = await Promise.all([
        api.getAccounts(),
        api.getCategories(),
        api.listTransactions({
          start_date: startDate,
          end_date: endDate,
          account_id: accountId,
          type,
          category_id: categoryId,
        }),
      ]);
      setAccounts(accs);
      setCategories(cats);
      setTransactions(txs);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startDate, endDate, accountId, type, categoryId]);

  async function handleConfirmDelete() {
    if (!pendingDelete) return;
    setDeleting(true);
    setError("");
    setSuccess("");
    try {
      await api.deleteTransaction(pendingDelete.id);
      setSuccess(`Deleted transaction #${pendingDelete.id}.`);
      setPendingDelete(null);
      await loadAll();
    } catch (err) {
      setError(err.message);
      setPendingDelete(null);
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div>
      <div className="section-header">
        <h2>Transaction History</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="card" style={{ marginBottom: "1rem" }}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="hist-start">Start Date</label>
            <input
              id="hist-start"
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="hist-end">End Date</label>
            <input
              id="hist-end"
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="hist-acc">Account</label>
            <select
              id="hist-acc"
              value={accountId}
              onChange={(e) => setAccountId(e.target.value)}
            >
              <option value="">All Accounts</option>
              {accounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {acc.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="hist-type">Type</label>
            <select id="hist-type" value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">All Types</option>
              <option value="income">Income</option>
              <option value="expense">Expense</option>
              <option value="transfer">Transfer</option>
              <option value="adjustment">Adjustment</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="hist-cat">Category</label>
            <select
              id="hist-cat"
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
            >
              <option value="">All Categories</option>
              {categories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.name} ({cat.kind})
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {loading ? (
        <Spinner label="Loading transactions..." />
      ) : transactions.length === 0 ? (
        <EmptyState
          title="No transactions found"
          description="Try clearing filters or record a new transaction."
        />
      ) : (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Type</th>
                <th>Account</th>
                <th>Category / To</th>
                <th>Amount</th>
                <th>Note</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {transactions.map((tx) => (
                <tr key={tx.id}>
                  <td>{tx.date}</td>
                  <td style={{ textTransform: "capitalize" }}>{tx.type}</td>
                  <td>{tx.account_name}</td>
                  <td>
                    {tx.type === "transfer"
                      ? `→ ${tx.to_account_name || "-"}`
                      : tx.category_name || "-"}
                  </td>
                  <td>{formatTxAmount(tx)}</td>
                  <td className="wrap-cell">{tx.note || "-"}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={() => setPendingDelete(tx)}
                      disabled={deleting}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title="Delete Transaction"
        message={
          pendingDelete
            ? `Delete transaction #${pendingDelete.id} (${pendingDelete.type} of ${formatINR(
                pendingDelete.amount
              )} on ${pendingDelete.date})?`
            : ""
        }
        busy={deleting}
        onCancel={() => setPendingDelete(null)}
        onConfirm={handleConfirmDelete}
      />
    </div>
  );
}
