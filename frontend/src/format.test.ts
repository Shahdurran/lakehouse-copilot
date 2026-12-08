import { describe, expect, it } from "vitest";
import { formatCell, toCsv } from "./format";

describe("formatCell", () => {
  it("formats numbers and numeric strings", () => {
    expect(formatCell(1234567.891)).toBe("1,234,567.89");
    expect(formatCell("42.5")).toBe("42.5");
  });
  it("renders nulls as an em dash", () => {
    expect(formatCell(null)).toBe("—");
  });
  it("leaves masked PII untouched", () => {
    expect(formatCell("***88")).toBe("***88");
  });
});

describe("toCsv", () => {
  it("escapes commas and quotes", () => {
    expect(toCsv(["a", "b"], [["x,y", 'say "hi"']])).toBe('a,b\n"x,y","say ""hi"""');
  });
});
