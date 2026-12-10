import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { Banner, ConfirmDialog, EmptyState, Spinner } from "../components/Common.jsx";
import {
  formatINR,
  toISODateLocal,
  validateMoneyInput,
  validateWholeNumberInput,
} from "../utils/format.js";

export default function TradesPage() {
  const [sideTab, setSideTab] = useState("buy");
  const [brokerCash, setBrokerCash] = useState("0.00");
  const [stocks, setStocks] = useState([]);
  const [trades, setTrades] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [stockId, setStockId] = useState("");
  const [tradeDate, setTradeDate] = useState(toISODateLocal(new Date()));
  const [quantity, setQuantity] = useState("1");
  const [price, setPrice] = useState("");
  const [charges, setCharges] = useState("0.00");
  const [note, setNote] = useState("");

  const [filterStockId, setFilterStockId] = useState("");
  const [filterSide, setFilterSide] = useState("");
  const [filterStartDate, setFilterStartDate] = useState("");
  const [filterEndDate, setFilterEndDate] = useState("");

  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [portfolio, stockRows, tradeRows] = await Promise.all([
        api.getPortfolio(),
        api.getStocks(),
        api.listStockTrades({
          stock_id: filterStockId,
          side: filterSide,
          start_date: filterStartDate,
          end_date: filterEndDate,
        }),
      ]);
      setBrokerCash(portfolio.broker_cash);
      setStocks(stockRows);
      setTrades(tradeRows);
      const activeStocks = stockRows.filter((s) => s.is_active);
      if (activeStocks.length > 0) {
        setStockId((prev) =>
          prev && activeStocks.some((s) => String(s.id) === prev)
            ? prev
            : String(activeStocks[0].id)
        );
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
  }, [filterStockId, filterSide, filterStartDate, filterEndDate]);

  const activeStocks = stocks.filter((s) => s.is_active);

  async function handleSubmitTrade(e) {
    e.preventDefault();
    setError("");
    setSuccess("");

    const qCheck = validateWholeNumberInput(quantity, { min: 1, label: "Quantity" });
    if (!qCheck.valid) return setError(qCheck.error);
    const pCheck = validateMoneyInput(price, { allowZero: false, label: "Price" });
    if (!pCheck.valid) return setError(pCheck.error);
    const cCheck = validateMoneyInput(charges || "0", { allowZero: true, label: "Charges" });
    if (!cCheck.valid) return setError(cCheck.error);

    setSubmitting(true);
    try {
      const created = await api.createStockTrade({
        stock_id: Number(stockId),
        side: sideTab,
        trade_date: tradeDate,
        quantity: qCheck.value,
        price: pCheck.normalized,
        charges: cCheck.normalized,
        note: note.trim() || null,
      });
      setPrice("");
      setCharges("0.00");
      setNote("");
      setSuccess(
        `Recorded ${created.side.toUpperCase()} ${created.quantity} ${created.stock_symbol} (${formatINR(
          created.total_amount
        )}).`
      );
      await loadAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmDelete() {
    if (!pendingDelete) return;
    setDeleting(true);
    setError("");
    setSuccess("");
    try {
      await api.deleteStockTrade(pendingDelete.id);
      setSuccess(`Deleted trade #${pendingDelete.id}.`);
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
        <h2>Stock Trades</h2>
      </div>

      <Banner kind="error" message={error} onDismiss={() => setError("")} />
      <Banner kind="success" message={success} onDismiss={() => setSuccess("")} />

      <div className="metrics-grid">
        <div className="card">
          <div className="metric-label">Available Broker Cash</div>
          <div className="metric-value">{formatINR(brokerCash)}</div>
        </div>
      </div>

      {loading && stocks.length === 0 ? (
        <Spinner label="Loading stocks and trades..." />
      ) : activeStocks.length === 0 ? (
        <EmptyState
          title="No active stocks"
          description="Add at least one active stock in Manage Stocks before recording trades."
        />
      ) : (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <div className="tabs">
            <button
              type="button"
              className={`tab-btn ${sideTab === "buy" ? "active" : ""}`}
              onClick={() => {
                setSideTab("buy");
                setError("");
                setSuccess("");
              }}
            >
              Buy
            </button>
            <button
              type="button"
              className={`tab-btn ${sideTab === "sell" ? "active" : ""}`}
              onClick={() => {
                setSideTab("sell");
                setError("");
                setSuccess("");
              }}
            >
              Sell
            </button>
          </div>

          <form onSubmit={handleSubmitTrade}>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="tr-stock">Stock</label>
                <select
                  id="tr-stock"
                  value={stockId}
                  onChange={(e) => setStockId(e.target.value)}
                >
                  {activeStocks.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.symbol} — {s.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="tr-date">Trade Date</label>
                <input
                  id="tr-date"
                  type="date"
                  value={tradeDate}
                  onChange={(e) => setTradeDate(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="tr-qty">Quantity</label>
                <input
                  id="tr-qty"
                  type="number"
                  min="1"
                  step="1"
                  value={quantity}
                  onChange={(e) => setQuantity(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="tr-price">
                  {sideTab === "buy" ? "Buy Price (Rs)" : "Sell Price (Rs)"}
                </label>
                <input
                  id="tr-price"
                  type="text"
                  inputMode="decimal"
                  placeholder="0.00"
                  value={price}
                  onChange={(e) => setPrice(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="tr-charges">Charges (Rs)</label>
                <input
                  id="tr-charges"
                  type="text"
                  inputMode="decimal"
                  value={charges}
                  onChange={(e) => setCharges(e.target.value)}
                />
              </div>
            </div>

            <div className="field">
              <label htmlFor="tr-note">Note (optional)</label>
              <input
                id="tr-note"
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Optional note"
              />
            </div>

            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? "Recording..."
                : sideTab === "buy"
                  ? "Record Buy"
                  : "Record Sell"}
            </button>
          </form>
        </div>
      )}

      <div className="card" style={{ marginBottom: "1rem" }}>
        <h3 className="card-title" style={{ marginBottom: "0.75rem" }}>
          Trade History Filters
        </h3>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="f-stock">Stock</label>
            <select
              id="f-stock"
              value={filterStockId}
              onChange={(e) => setFilterStockId(e.target.value)}
            >
              <option value="">All Stocks</option>
              {stocks.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.symbol} — {s.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-side">Side</label>
            <select
              id="f-side"
              value={filterSide}
              onChange={(e) => setFilterSide(e.target.value)}
            >
              <option value="">All</option>
              <option value="buy">Buy</option>
              <option value="sell">Sell</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-start">Start Date</label>
            <input
              id="f-start"
              type="date"
              value={filterStartDate}
              onChange={(e) => setFilterStartDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="f-end">End Date</label>
            <input
              id="f-end"
              type="date"
              value={filterEndDate}
              onChange={(e) => setFilterEndDate(e.target.value)}
            />
          </div>
        </div>
      </div>

      {loading ? (
        <Spinner label="Loading trade history..." />
      ) : trades.length === 0 ? (
        <EmptyState
          title="No stock trades found"
          description="Record a buy or sell trade above or clear filters."
        />
      ) : (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Side</th>
                <th>Symbol</th>
                <th>Qty</th>
                <th>Price</th>
                <th>Charges</th>
                <th>Total</th>
                <th>Note</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((tr) => (
                <tr key={tr.id}>
                  <td>{tr.trade_date}</td>
                  <td>
                    <span
                      className={`badge ${tr.side === "buy" ? "badge-ok" : "badge-near"}`}
                    >
                      {tr.side.toUpperCase()}
                    </span>
                  </td>
                  <td>
                    <strong>{tr.stock_symbol}</strong>
                  </td>
                  <td>{tr.quantity}</td>
                  <td>{formatINR(tr.price)}</td>
                  <td>{formatINR(tr.charges)}</td>
                  <td>{formatINR(tr.total_amount)}</td>
                  <td className="wrap-cell">{tr.note || "-"}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={() => setPendingDelete(tr)}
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
        title="Delete Stock Trade"
        message={
          pendingDelete
            ? `Delete ${pendingDelete.side.toUpperCase()} ${pendingDelete.quantity} ${
                pendingDelete.stock_symbol
              } on ${pendingDelete.trade_date}?`
            : ""
        }
        busy={deleting}
        onCancel={() => setPendingDelete(null)}
        onConfirm={handleConfirmDelete}
      />
    </div>
  );
}
