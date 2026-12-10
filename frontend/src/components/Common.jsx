import React from "react";

export function Spinner({ label = "Loading..." }) {
  return (
    <div className="spinner-box" role="status" aria-live="polite">
      <div className="spinner" />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({ title, description }) {
  return (
    <div className="empty-state">
      <strong>{title}</strong>
      {description ? <p style={{ margin: "0.35rem 0 0" }}>{description}</p> : null}
    </div>
  );
}

export function Banner({ kind = "error", message, children, onDismiss }) {
  const content = message || children;
  if (!content) return null;
  return (
    <div className={`alert alert-${kind}`} role="alert">
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.75rem" }}>
        <div>{content}</div>
        {onDismiss ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={onDismiss}
            aria-label="Dismiss"
          >
            Dismiss
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = "Delete",
  busy = false,
  onConfirm,
  onCancel,
}) {
  if (!open) return null;
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-card">
        <h3 style={{ marginTop: 0, marginBottom: "0.5rem" }}>{title}</h3>
        <p style={{ margin: 0, color: "var(--text-muted)" }}>{message}</p>
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? "Working..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
