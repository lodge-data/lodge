import { describe, expect, it } from "vitest";
import {
  groupName,
  groupShare,
  howSentence,
  shownSumCheck,
  type BreakdownI18n,
} from "./breakdownText";
import { compactRefs, recordRef, type ValueBreakdown } from "./valueBreakdownApi";

const i18n: BreakdownI18n = {
  locale: "en-US",
  t: (message, values = {}) =>
    String(typeof message === "string" ? message : message.defaultMessage)
      .replace(/\{(\w+)\}/g, (match, key: string) => (key !== "count" && key in values ? String(values[key]) : match))
      .replace(/\{count, plural, one \{([^}]*)\} other \{([^}]*)\}\}/g, (_m, one: string, other: string) =>
        (values.count === 1 ? one : other).replace("#", String(values.count)),
      ),
  formatNumber: (value) => (value === null || value === undefined ? "" : value.toLocaleString("en-US")),
  formatDateTime: (value, options) =>
    new Intl.DateTimeFormat("en-US", { ...options }).format(new Date(String(value))),
  formatPercent: (value) => `${value}`,
};

const INVOICE_A = "00000000-0000-4000-8000-00000000000a";
const INVOICE_B = "00000000-0000-4000-8000-00000000000b";

function breakdown(overrides: Partial<ValueBreakdown> = {}): ValueBreakdown {
  return {
    contributors: { total: 95, shown: 95, hidden: 0, deleted: 0 },
    types: [{ key: "invoice", label: "Invoice", count: 95, total: 80_000 }],
    reads: [
      { name: "amount", label: "Amount", value_type: "number" },
      { name: "due_date", label: "Due date", value_type: "date" },
    ],
    measure: { name: "amount", field: "prop:amount", label: "Amount", total: 80_000, counted: 95, withheld: 0 },
    filtered: 95,
    filtered_total: 80_000,
    dimensions: [],
    fields: [],
    records: { items: [], total: 0, offset: 0, has_more: false },
    ...overrides,
  };
}

describe("compactRefs", () => {
  it("sends each record once with every property read from it, in order", () => {
    expect(
      compactRefs([
        { entityId: INVOICE_A, property: "amount" },
        { entityId: INVOICE_A, property: "due_date" },
        { entityId: INVOICE_B, property: "amount" },
        { entityId: INVOICE_A, property: "amount" },
        { relationshipId: INVOICE_B },
      ]),
    ).toEqual([
      { entity_id: INVOICE_A, property_names: ["amount", "due_date"] },
      { entity_id: INVOICE_B, property_names: ["amount"] },
      { relationship_id: INVOICE_B, property_names: [] },
    ]);
  });
});

describe("howSentence", () => {
  it("says what the app read when it did not say how it computed the value", () => {
    expect(howSentence(undefined, breakdown(), i18n)).toBe(
      "Computed by the app from Amount and Due date of 95 Invoice records",
    );
  });

  it("says the app's own operation and filter", () => {
    expect(howSentence({ op: "sum", measure: "amount", where: "status is open" }, breakdown(), i18n)).toBe(
      "Sum of Amount over 95 Invoice records where status is open",
    );
    expect(howSentence({ op: "count" }, breakdown({ measure: null }), i18n)).toBe("Count of 95 Invoice records");
  });

  it("names no type when the inputs are of several", () => {
    const mixed = breakdown({
      types: [
        { key: "invoice", label: "Invoice", count: 90, total: 1 },
        { key: "credit", label: "Credit", count: 5, total: 1 },
      ],
    });
    expect(howSentence({ op: "average", measure: "amount" }, mixed, i18n)).toBe("Average Amount over 95 records");
  });
});

describe("shown value check", () => {
  it("compares the number the app passed with the server's sum", () => {
    const total = breakdown({ measure: { name: "amount", field: "prop:amount", label: "Amount", total: 58_405.6, counted: 95, withheld: 0 } });
    expect(shownSumCheck(undefined, 58_405.6, total)).toBe("matches");
    expect(shownSumCheck(undefined, 58_405.600000000006, total)).toBe("matches");
    expect(shownSumCheck(undefined, 58_406, total)).toBe("differs");
  });

  it("says nothing without a number to compare", () => {
    expect(shownSumCheck(undefined, undefined, breakdown())).toBeNull();
  });

  it("does not second-guess a value the app says it filtered or did not sum", () => {
    expect(shownSumCheck({ op: "sum", measure: "amount", where: "status is open" }, 58_406, breakdown())).toBeNull();
    expect(shownSumCheck({ op: "average", measure: "amount" }, 842, breakdown())).toBeNull();
    expect(shownSumCheck(undefined, 58_406, breakdown({ measure: null }))).toBeNull();
  });
});

describe("breakdown navigation", () => {
  it("uses the month in UTC and the current group's share of the filtered total", () => {
    const group = { key: "2026-01", label: null, count: 2, total: 30 };
    expect(groupName({ kind: "month" }, group, i18n)).toBe("Jan 2026");
    expect(groupShare(group, breakdown({ filtered_total: 60 }))).toBe(0.5);
    expect(groupShare(group, breakdown({ filtered_total: 0, filtered: 8 }))).toBe(0.25);
  });

  it("opens the property returned for this contributor without guessing a hidden measure", () => {
    const record = {
      id: INVOICE_A, kind: "entity" as const, name: "Invoice A", type_label: "Invoice",
      measure: null, values: {}, property: "due_date",
    };
    expect(recordRef(record)).toEqual({ entityId: INVOICE_A, property: "due_date" });
    expect(recordRef({ ...record, property: null })).toEqual({ entityId: INVOICE_A });
  });
});
