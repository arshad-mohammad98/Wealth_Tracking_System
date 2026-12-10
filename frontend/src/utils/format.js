const enINIntegerFormatter = new Intl.NumberFormat("en-IN");

/**
 * Parse a decimal money string into exact BigInt paise without floating-point math.
 */
export function parseMoneyToPaise(raw) {
  if (raw === null || raw === undefined) {
    throw new Error("Amount is required.");
  }
  const str = String(raw).trim();
  const match = /^([+-])?(\d+)(?:\.(\d+))?$/.exec(str);
  if (!match) {
    throw new Error(`Invalid monetary value: ${raw}`);
  }
  const sign = match[1] === "-" ? -1n : 1n;
  const intPart = BigInt(match[2]);
  const fracRaw = match[3] || "";
  if (fracRaw.length > 2) {
    throw new Error("Amount must have at most 2 decimal places.");
  }
  const fracPadded = fracRaw.padEnd(2, "0");
  return sign * (intPart * 100n + BigInt(fracPadded));
}

/**
 * Convert BigInt paise back to a canonical 2-decimal string (e.g. "123.45").
 */
export function paiseToString(paise) {
  const negative = paise < 0n;
  const absVal = negative ? -paise : paise;
  const intPart = absVal / 100n;
  const fracPart = String(absVal % 100n).padStart(2, "0");
  return `${negative ? "-" : ""}${intPart}.${fracPart}`;
}

/**
 * Format a numeric/string money value using Indian grouping: Rs 1,23,456.00.
 * Never uses IEEE-754 floating-point math.
 */
export function formatINR(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const str = String(value).trim();
  const match = /^(-)?(\d+)(?:\.(\d+))?$/.exec(str);
  if (!match) {
    return String(value);
  }
  const isNegative = Boolean(match[1]);
  const intDigits = BigInt(match[2]);
  const fracRaw = (match[3] || "").slice(0, 2).padEnd(2, "0");
  const grouped = enINIntegerFormatter.format(intDigits);
  const prefix = isNegative && (intDigits > 0n || fracRaw !== "00") ? "-Rs " : "Rs ";
  return `${prefix}${grouped}.${fracRaw}`;
}

/**
 * Compute exact difference (counted - current) in paise without floating-point math.
 */
export function subtractMoney(countedStr, currentStr) {
  const countedPaise = parseMoneyToPaise(countedStr);
  const currentPaise = parseMoneyToPaise(currentStr);
  const diffPaise = countedPaise - currentPaise;
  const absPaise = diffPaise < 0n ? -diffPaise : diffPaise;
  return {
    diffPaise,
    sign: diffPaise > 0n ? "plus" : diffPaise < 0n ? "minus" : "zero",
    absString: paiseToString(absPaise),
    signedFormatted:
      diffPaise > 0n
        ? `+${formatINR(paiseToString(absPaise))}`
        : diffPaise < 0n
          ? `-${formatINR(paiseToString(absPaise))}`
          : formatINR("0.00"),
  };
}

export function formatPct(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  return `${String(value).trim()}%`;
}

/**
 * Validate a decimal money input string in the browser (positive, max 2 decimals).
 */
export function validateMoneyInput(raw, { allowZero = false, label = "Amount", max = null } = {}) {
  const str = String(raw ?? "").trim();
  if (!str) {
    return { valid: false, error: `${label} is required.` };
  }
  if (!/^\d+(?:\.\d{1,2})?$/.test(str)) {
    return {
      valid: false,
      error: `${label} must be a valid non-negative number with at most 2 decimal places.`,
    };
  }
  const paise = parseMoneyToPaise(str);
  if (!allowZero && paise <= 0n) {
    return { valid: false, error: `${label} must be greater than 0.` };
  }
  if (max !== null) {
    const maxPaise = parseMoneyToPaise(max);
    if (paise > maxPaise) {
      return { valid: false, error: `${label} cannot exceed ${max}.` };
    }
  }
  return { valid: true, error: null, normalized: paiseToString(paise) };
}

export function validateWholeNumberInput(raw, { min = 1, max = null, label = "Quantity" } = {}) {
  const str = String(raw ?? "").trim();
  if (!/^\d+$/.test(str)) {
    return { valid: false, error: `${label} must be a whole number.` };
  }
  const num = Number.parseInt(str, 10);
  if (num < min) {
    return { valid: false, error: `${label} must be at least ${min}.` };
  }
  if (max !== null && num > max) {
    return { valid: false, error: `${label} cannot exceed ${max}.` };
  }
  return { valid: true, error: null, value: num };
}

export function toISODateLocal(dateObj) {
  const y = dateObj.getFullYear();
  const m = String(dateObj.getMonth() + 1).padStart(2, "0");
  const d = String(dateObj.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function resolveDatePreset(preset, refDate = new Date()) {
  const end = new Date(refDate.getFullYear(), refDate.getMonth(), refDate.getDate());
  if (preset === "This week") {
    const day = end.getDay(); // 0=Sun..6=Sat
    const diffToMon = day === 0 ? 6 : day - 1;
    const start = new Date(end);
    start.setDate(end.getDate() - diffToMon);
    return { startDate: toISODateLocal(start), endDate: toISODateLocal(end) };
  }
  if (preset === "This month") {
    const start = new Date(end.getFullYear(), end.getMonth(), 1);
    return { startDate: toISODateLocal(start), endDate: toISODateLocal(end) };
  }
  if (preset === "Last 30 days") {
    const start = new Date(end);
    start.setDate(end.getDate() - 29);
    return { startDate: toISODateLocal(start), endDate: toISODateLocal(end) };
  }
  const start = new Date(end.getFullYear(), end.getMonth(), 1);
  return { startDate: toISODateLocal(start), endDate: toISODateLocal(end) };
}
