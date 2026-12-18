import { describe, expect, it } from "vitest";
import { direction, fmtPct, fmtPrice, fmtSigned, venueOf } from "./format";
import { ema, sma } from "./indicators";
import { LAYOUT_KEY, LAYOUT_VERSION, clearLayout, loadLayout, saveLayout, type StorageLike } from "./layout";
import { tzOffsetSeconds } from "./time";

function memoryStorage(): StorageLike & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, v), removeItem: (k) => void data.delete(k) };
}

describe("indicators mirror the Python reference", () => {
  it("sma", () => expect(sma([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4]));
  it("ema seeded with sma", () => expect(ema([10, 11, 9, 12, 13], 3)).toEqual([null, null, 10, 11, 12]));
  it("short input", () => expect(ema([1, 2], 3)).toEqual([null, null]));
});

describe("format", () => {
  it("never renders missing values as zero", () => {
    expect(fmtPrice(null)).toBe("—");
    expect(fmtPct(undefined)).toBe("—");
  });
  it("signs and lakh grouping", () => {
    expect(fmtSigned(1.234)).toBe("+1.23");
    expect(fmtSigned(-1.234)).toBe("−1.23");
    expect(fmtPct(-0.5)).toBe("−0.50%");
    expect(fmtPrice(123456.789, "INR")).toBe("1,23,456.79");
    expect(fmtPrice(123456.789, "USD")).toBe("123,456.79");
    expect(direction(0)).toBe("flat");
    expect(venueOf("dhan:INX_EQ:10000025")).toBe("US");
  });
});

describe("time zones", () => {
  it("IST is +05:30 all year", () => expect(tzOffsetSeconds(1794541500, "Asia/Kolkata")).toBe(19800));
  it("New York follows DST", () => {
    expect(tzOffsetSeconds(Date.UTC(2026, 0, 15, 15) / 1000, "America/New_York")).toBe(-18000);
    expect(tzOffsetSeconds(Date.UTC(2026, 6, 15, 15) / 1000, "America/New_York")).toBe(-14400);
  });
});

describe("layout persistence", () => {
  it("round-trips and rejects other schema versions or corrupt data", () => {
    const s = memoryStorage();
    expect(loadLayout(s)).toBeNull();
    saveLayout(s, { grid: 1 });
    expect(loadLayout(s)).toEqual({ grid: 1 });
    s.setItem(LAYOUT_KEY, JSON.stringify({ version: LAYOUT_VERSION - 1, layout: { grid: 1 } }));
    expect(loadLayout(s)).toBeNull();
    s.setItem(LAYOUT_KEY, "{not json");
    expect(loadLayout(s)).toBeNull();
    clearLayout(s);
    expect(s.data.size).toBe(0);
  });
});
