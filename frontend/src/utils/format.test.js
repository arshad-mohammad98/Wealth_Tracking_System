import { describe, expect, it } from "vitest";
import {
  formatINR,
  parseMoneyToPaise,
  resolveDatePreset,
  subtractMoney,
  validateMoneyInput,
  validateWholeNumberInput,
} from "./format.js";

describe("formatINR", () => {
  it.each([
    ["0", "Rs 0.00"],
    ["0.00", "Rs 0.00"],
    ["5", "Rs 5.00"],
    ["999", "Rs 999.00"],
    ["1000", "Rs 1,000.00"],
    ["12345", "Rs 12,345.00"],
    ["123456", "Rs 1,23,456.00"],
    ["1234567.89", "Rs 12,34,567.89"],
    ["10000000", "Rs 1,00,00,000.00"],
    ["-123456.5", "-Rs 1,23,456.50"],
    ["9999999999.99", "Rs 9,99,99,99,999.99"],
  ])("formats %s -> %s", (input, expected) => {
    expect(formatINR(input)).toBe(expected);
  });

  it("returns dash for null or empty values", () => {
    expect(formatINR(null)).toBe("-");
    expect(formatINR("")).toBe("-");
  });
});

describe("subtractMoney (exact paise arithmetic)", () => {
  it("computes positive, negative, and zero cash-count differences without float drift", () => {
    const plus = subtractMoney("500.10", "499.90");
    expect(plus.sign).toBe("plus");
    expect(plus.absString).toBe("0.20");
    expect(plus.signedFormatted).toBe("+Rs 0.20");

    const minus = subtractMoney("100.00", "250.75");
    expect(minus.sign).toBe("minus");
    expect(minus.absString).toBe("150.75");
    expect(minus.signedFormatted).toBe("-Rs 150.75");

    const zero = subtractMoney("300", "300.00");
    expect(zero.sign).toBe("zero");
    expect(zero.absString).toBe("0.00");
  });

  it("parses paise accurately", () => {
    expect(parseMoneyToPaise("123.45")).toBe(12345n);
    expect(() => parseMoneyToPaise("12.345")).toThrow();
  });
});

describe("browser validation helpers", () => {
  it("rejects zero, negative, and >2 decimals on positive money inputs", () => {
    expect(validateMoneyInput("0").valid).toBe(false);
    expect(validateMoneyInput("-5").valid).toBe(false);
    expect(validateMoneyInput("10.123").valid).toBe(false);
    expect(validateMoneyInput("250.5").normalized).toBe("250.50");
    expect(validateMoneyInput("0", { allowZero: true }).normalized).toBe("0.00");
  });

  it("validates whole numbers", () => {
    expect(validateWholeNumberInput("0").valid).toBe(false);
    expect(validateWholeNumberInput("2.5").valid).toBe(false);
    expect(validateWholeNumberInput("10").value).toBe(10);
  });

  it("resolves dashboard date presets", () => {
    const wednesday = new Date(2026, 11, 9);
    expect(resolveDatePreset("This week", wednesday)).toEqual({
      startDate: "2026-12-07",
      endDate: "2026-12-09",
    });
    expect(resolveDatePreset("This month", wednesday)).toEqual({
      startDate: "2026-12-01",
      endDate: "2026-12-09",
    });
    expect(resolveDatePreset("Last 30 days", wednesday)).toEqual({
      startDate: "2026-11-10",
      endDate: "2026-12-09",
    });
  });
});
