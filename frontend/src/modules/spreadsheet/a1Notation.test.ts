import { describe, expect, it } from "vitest";
import { addressColumn, cellRef, columnLetters } from "./a1Notation";

describe("a1Notation", () => {
  it("names columns and cells", () => {
    expect(columnLetters(0)).toBe("A");
    expect(columnLetters(26)).toBe("AA");
    expect(cellRef(86, 16)).toBe("Q87");
  });

  it("reads the column part of an address", () => {
    expect(addressColumn("F30")).toBe("F");
    expect(addressColumn("AB12")).toBe("AB");
    expect(addressColumn(undefined)).toBeNull();
    expect(addressColumn("not an address")).toBeNull();
  });
});
