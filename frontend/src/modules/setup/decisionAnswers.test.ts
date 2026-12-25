import { describe, expect, it } from "vitest";

import { cellText, defaultOptionIndex, exampleTable } from "./decisionAnswers";

describe("exampleTable", () => {
  it("builds columns from the union of row keys", () => {
    const table = exampleTable({
      examples: [{ a: "1" }, { a: "2", b: "x" }],
    });
    expect(table?.columns.map((column) => column.key)).toEqual(["a", "b"]);
    expect(table?.rows).toHaveLength(2);
  });

  it("uses declared column labels", () => {
    const table = exampleTable({
      examples: [{ name: "A" }],
      columns: [{ key: "name", label: "Customer name" }],
    });
    expect(table?.columns).toEqual([{ key: "name", label: "Customer name" }]);
  });

  it("wraps scalar examples in a value column", () => {
    expect(exampleTable({ examples: ["x"] })?.columns[0].key).toBe("value");
  });

  it("returns null when there is nothing to show", () => {
    expect(exampleTable({})).toBeNull();
    expect(exampleTable({ examples: [] })).toBeNull();
  });
});

describe("cellText", () => {
  it("never shortens long text", () => {
    const long = "x".repeat(500);
    expect(cellText(long)).toBe(long);
  });

  it("renders objects as JSON and null as empty", () => {
    expect(cellText({ a: 1 })).toBe('{"a":1}');
    expect(cellText(null)).toBe("");
  });
});

describe("defaultOptionIndex", () => {
  const options = [
    { value: "a", label: "A" },
    { value: { id: 2 }, label: "B" },
  ];
  it("finds primitive and object defaults", () => {
    expect(defaultOptionIndex(options, "a")).toBe(0);
    expect(defaultOptionIndex(options, { id: 2 })).toBe(1);
  });
  it("returns -1 without a default", () => {
    expect(defaultOptionIndex(options, null)).toBe(-1);
    expect(defaultOptionIndex(options, "zzz")).toBe(-1);
  });
});
