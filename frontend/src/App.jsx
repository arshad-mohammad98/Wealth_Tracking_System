import React, { useCallback, useEffect, useState } from "react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { API_BASE_URL, api } from "./api.js";
import AddTransactionPage from "./pages/AddTransactionPage.jsx";
import AffordabilityPage from "./pages/AffordabilityPage.jsx";
import BudgetsPage from "./pages/BudgetsPage.jsx";
import EmergencyFundPage from "./pages/EmergencyFundPage.jsx";
import GoalsPage from "./pages/GoalsPage.jsx";
import NetWorthPage from "./pages/NetWorthPage.jsx";
import RebalancePage from "./pages/RebalancePage.jsx";
import RecurringPage from "./pages/RecurringPage.jsx";
import ReportsPage from "./pages/ReportsPage.jsx";
import AlertsPage from "./pages/AlertsPage.jsx";
import DashboardPage from "./pages/DashboardPage.jsx";
import HistoryPage from "./pages/HistoryPage.jsx";
import ManageStocksPage from "./pages/ManageStocksPage.jsx";
import PortfolioPage from "./pages/PortfolioPage.jsx";
import RulesPage from "./pages/RulesPage.jsx";
import TradesPage from "./pages/TradesPage.jsx";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard" },
  { to: "/add-transaction", label: "Add Transaction" },
  { to: "/history", label: "History" },
  { to: "/goals", label: "Goals" },
  { to: "/recurring", label: "Recurring" },
  { to: "/budgets", label: "Budgets" },
  { to: "/emergency-fund", label: "Emergency Fund" },
  { to: "/reports", label: "Reports" },
  { to: "/net-worth", label: "Net Worth" },
  { to: "/portfolio", label: "Portfolio" },
  { to: "/rebalance", label: "Rebalance" },
  { to: "/stocks", label: "Manage Stocks" },
  { to: "/trades", label: "Trades" },
  { to: "/affordability", label: "Affordability" },
  { to: "/rules", label: "Rules" },
  { to: "/alerts", label: "Alerts" },
];

export default function App() {
  const [theme, setTheme] = useState(
    () => localStorage.getItem("wealth_theme") || "light"
  );
  const [menuOpen, setMenuOpen] = useState(false);
  const [healthState, setHealthState] = useState({
    checking: true,
    online: true,
    detail: "",
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("wealth_theme", theme);
  }, [theme]);

  const checkHealth = useCallback(async () => {
    setHealthState((prev) => ({ ...prev, checking: true }));
    try {
      const data = await api.getHealth();
      const healthy = data?.status === "ok" && data?.database === "connected";
      setHealthState({
        checking: false,
        online: healthy,
        detail: healthy
          ? "Backend healthy • MySQL connected"
          : `Unexpected health status: ${JSON.stringify(data)}`,
      });
    } catch (err) {
      setHealthState({
        checking: false,
        online: false,
        detail: err.message || `Could not reach ${API_BASE_URL}`,
      });
    }
  }, []);

  useEffect(() => {
    checkHealth();
  }, [checkHealth]);

  return (
    <BrowserRouter>
      <div className="app-shell">
        <div
          className={`drawer-backdrop ${menuOpen ? "open" : ""}`}
          onClick={() => setMenuOpen(false)}
          aria-hidden="true"
        />

        <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
          <div className="sidebar-brand">
            <div>
              <h1>Wealth Tracker</h1>
              <small>Alert-Only Portfolio</small>
            </div>
            <button
              type="button"
              className="menu-btn"
              onClick={() => setMenuOpen(false)}
              aria-label="Close navigation"
            >
              ✕
            </button>
          </div>

          <nav className="nav-list" aria-label="Primary navigation">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
                onClick={() => setMenuOpen(false)}
              >
                {item.label}
              </NavLink>
            ))}
          </nav>

          <div className="sidebar-footer">
            <button
              type="button"
              className="btn"
              onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
            >
              {theme === "light" ? "Dark Mode" : "Light Mode"}
            </button>
            <button
              type="button"
              className="btn"
              onClick={checkHealth}
              disabled={healthState.checking}
            >
              {healthState.checking ? "Checking..." : "Check Backend"}
            </button>
            <small style={{ color: "var(--text-muted)", wordBreak: "break-all" }}>
              API: {API_BASE_URL}
            </small>
          </div>
        </aside>

        <div className="main-area">
          <header className="topbar">
            <div className="topbar-left">
              <button
                type="button"
                className="menu-btn"
                onClick={() => setMenuOpen(true)}
                aria-label="Open navigation"
              >
                ☰
              </button>
              <strong>Wealth_Tracking_System</strong>
            </div>
            <span
              className={`badge ${
                healthState.checking
                  ? "badge-neutral"
                  : healthState.online
                    ? "badge-ok"
                    : "badge-danger"
              }`}
            >
              {healthState.checking
                ? "Checking..."
                : healthState.online
                  ? "Connected"
                  : "Backend offline"}
            </span>
          </header>

          {!healthState.checking && !healthState.online ? (
            <div className="offline-banner" role="alert">
              <span>Backend offline: {healthState.detail}</span>
              <button type="button" className="btn btn-sm" onClick={checkHealth}>
                Retry
              </button>
            </div>
          ) : null}

          <main className="page-content">
            <Routes>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/add-transaction" element={<AddTransactionPage />} />
              <Route path="/history" element={<HistoryPage />} />
              <Route path="/goals" element={<GoalsPage />} />
              <Route path="/recurring" element={<RecurringPage />} />
              <Route path="/budgets" element={<BudgetsPage />} />
              <Route path="/emergency-fund" element={<EmergencyFundPage />} />
              <Route path="/reports" element={<ReportsPage />} />
              <Route path="/net-worth" element={<NetWorthPage />} />
              <Route path="/portfolio" element={<PortfolioPage />} />
              <Route path="/rebalance" element={<RebalancePage />} />
              <Route path="/stocks" element={<ManageStocksPage />} />
              <Route path="/trades" element={<TradesPage />} />
              <Route path="/affordability" element={<AffordabilityPage />} />
              <Route path="/rules" element={<RulesPage />} />
              <Route path="/alerts" element={<AlertsPage />} />
            </Routes>
          </main>
        </div>
      </div>
    </BrowserRouter>
  );
}
