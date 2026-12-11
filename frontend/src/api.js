const DEFAULT_API_URL = "http://127.0.0.1:8000";

export const API_BASE_URL = (
  import.meta.env.VITE_API_URL || DEFAULT_API_URL
).replace(/\/+$/, "");

export class APIError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.name = "APIError";
    this.status = status;
  }
}

async function extractErrorMessage(response) {
  try {
    const data = await response.json();
    if (typeof data?.detail === "string" && data.detail.trim()) {
      return data.detail;
    }
    if (Array.isArray(data?.detail) && data.detail.length > 0) {
      return data.detail
        .map((item) => {
          const loc = Array.isArray(item?.loc)
            ? item.loc.filter((part) => part !== "body").join(".")
            : "";
          const msg = item?.msg || "Invalid input";
          return loc ? `${loc}: ${msg}` : msg;
        })
        .join("; ");
    }
  } catch {
    // Fall through to HTTP status text
  }
  return `Backend returned HTTP ${response.status}.`;
}

function buildQuery(params = {}) {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([key, val]) => {
    if (val !== undefined && val !== null && val !== "") {
      sp.set(key, String(val));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

async function request(path, { method = "GET", params, body, timeoutMs = 10000 } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${API_BASE_URL}${path}${buildQuery(params)}`;

  const headers = {};
  const init = {
    method,
    headers,
    signal: controller.signal,
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, init);
  } catch (err) {
    clearTimeout(timer);
    if (err?.name === "AbortError") {
      throw new APIError(`Request timed out after ${timeoutMs / 1000}s.`, 0);
    }
    throw new APIError(`Could not reach backend at ${API_BASE_URL}.`, 0);
  }
  clearTimeout(timer);

  if (!response.ok) {
    const message = await extractErrorMessage(response);
    throw new APIError(message, response.status);
  }

  return response.json();
}

export const api = {
  getHealth: () => request("/health", { timeoutMs: 5000 }),
  getAccounts: () => request("/accounts"),
  getSummary: () => request("/summary"),
  getCategories: (kind) => request("/categories", { params: { kind } }),
  createTransaction: (payload) => request("/transactions", { method: "POST", body: payload }),
  listTransactions: (filters = {}) => request("/transactions", { params: filters }),
  deleteTransaction: (id) => request(`/transactions/${id}`, { method: "DELETE" }),
  getPeriodReport: (startDate, endDate) =>
    request("/report/period", { params: { start_date: startDate, end_date: endDate } }),

  getStocks: (activeOnly = false) =>
    request("/stocks", { params: activeOnly ? { active_only: "true" } : undefined }),
  createStock: (payload) => request("/stocks", { method: "POST", body: payload }),
  updateStock: (id, payload) => request(`/stocks/${id}`, { method: "PUT", body: payload }),
  updateStockPrice: (id, currentPrice) =>
    request(`/stocks/${id}/price`, { method: "PUT", body: { current_price: currentPrice } }),

  createStockTrade: (payload) => request("/stock-trades", { method: "POST", body: payload }),
  listStockTrades: (filters = {}) => request("/stock-trades", { params: filters }),
  deleteStockTrade: (id) => request(`/stock-trades/${id}`, { method: "DELETE" }),

  getPortfolio: () => request("/portfolio"),
  getSettings: () => request("/settings"),
  updateSettings: (payload) => request("/settings", { method: "PUT", body: payload }),

  getStockRule: (stockId) => request(`/stocks/${stockId}/rule`),
  updateStockRule: (stockId, payload) =>
    request(`/stocks/${stockId}/rule`, { method: "PUT", body: payload }),
  resetRule: (ruleId) => request(`/rules/${ruleId}/reset`, { method: "POST" }),

  refreshPrices: () => request("/prices/refresh", { method: "POST", timeoutMs: 30000 }),
  getPriceHistory: (stockId) => request("/prices/history", { params: { stock_id: stockId } }),

  listAlerts: (filters = {}) => request("/alerts", { params: filters }),
  sendTestAlert: () => request("/alerts/test", { method: "POST", timeoutMs: 15000 }),
  getMonitoringStatus: () => request("/monitoring/status"),

  // Phase 4A: Goals
  getGoals: () => request("/goals"),
  createGoal: (payload) =>
    request("/goals", { method: "POST", body: JSON.stringify(payload) }),
  updateGoal: (goalId, payload) =>
    request(`/goals/${goalId}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteGoal: (goalId) =>
    request(`/goals/${goalId}`, { method: "DELETE" }),
  completeGoal: (goalId) =>
    request(`/goals/${goalId}/complete`, { method: "POST" }),
  cancelGoal: (goalId) =>
    request(`/goals/${goalId}/cancel`, { method: "POST" }),
  runDailyGoalJob: () =>
    request("/jobs/daily/run", { method: "POST", timeoutMs: 20000 }),

  // Phase 4A Part 2: Recurring Transfers & Upcoming Dashboard
  getRecurring: () => request("/recurring"),
  createRecurring: (payload) =>
    request("/recurring", { method: "POST", body: JSON.stringify(payload) }),
  updateRecurring: (recurringId, payload) =>
    request(`/recurring/${recurringId}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteRecurring: (recurringId) =>
    request(`/recurring/${recurringId}`, { method: "DELETE" }),
  getRecurringOccurrences: (filters = {}) =>
    request("/recurring/occurrences", { params: filters }),
  markRecurringDone: (occurrenceId, payload) =>
    request(`/recurring/occurrences/${occurrenceId}/done`, {
      method: "POST",
      body: payload ? JSON.stringify(payload) : undefined,
    }),
  skipRecurringOccurrence: (occurrenceId) =>
    request(`/recurring/occurrences/${occurrenceId}/skip`, { method: "POST" }),
  getDashboardUpcoming: () => request("/dashboard/upcoming"),

  // Phase 4B Part 1: Rebalance, Category Budgets & Low-Balance Alerts
  getRebalance: () => request("/rebalance"),
  getBudgets: () => request("/budgets"),
  createBudget: (payload) =>
    request("/budgets", { method: "POST", body: JSON.stringify(payload) }),
  updateBudget: (budgetId, payload) =>
    request(`/budgets/${budgetId}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteBudget: (budgetId) =>
    request(`/budgets/${budgetId}`, { method: "DELETE" }),
  getBudgetsStatus: (month = "") =>
    request("/budgets/status", { params: month ? { month } : {} }),
  getBalanceAlerts: () => request("/balance-alerts"),
  createBalanceAlert: (payload) =>
    request("/balance-alerts", { method: "POST", body: JSON.stringify(payload) }),
  updateBalanceAlert: (alertId, payload) =>
    request(`/balance-alerts/${alertId}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteBalanceAlert: (alertId) =>
    request(`/balance-alerts/${alertId}`, { method: "DELETE" }),
};
