import { describe, expect, it } from "vitest";
import { formatPrice, parsePriceToCents, toIsoWithOffset } from "./format.js";

describe("parsePriceToCents", () => {
  it("accepts dot and comma decimals", () => {
    expect(parsePriceToCents("12.50")).toBe(1250);
    expect(parsePriceToCents("12,5")).toBe(1250);
    expect(parsePriceToCents(" 7 ")).toBe(700);
    expect(parsePriceToCents("0")).toBe(0);
  });
  it("rejects anything else", () => {
    for (const bad of ["", "abc", "-1", "1.234", "1e3", "12.", "1 2"]) {
      expect(parsePriceToCents(bad), bad).toBeNull();
    }
  });
});

describe("toIsoWithOffset", () => {
  it("adds seconds and the local offset, keeping the same moment", () => {
    const result = toIsoWithOffset("2026-12-10T10:00");
    expect(result).toMatch(/^2026-12-10T10:00:00[+-]\d{2}:\d{2}$/);
    expect(new Date(result).getTime()).toBe(new Date("2026-12-10T10:00").getTime());
  });
  it("rejects empty or malformed values", () => {
    expect(toIsoWithOffset("")).toBeNull();
    expect(toIsoWithOffset("2026-12-10")).toBeNull();
    expect(toIsoWithOffset("2026-13-45T99:99")).toBeNull();
  });
});

describe("formatPrice", () => {
  it("writes euros", () => {
    expect(formatPrice(1250, "en")).toContain("12.50");
    expect(formatPrice(1250, "bg")).toMatch(/12,50/);
  });
});
