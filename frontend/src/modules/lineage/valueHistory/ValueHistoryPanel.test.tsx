// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (importOriginal) => {
  const format = (message: string | { defaultMessage: string }, values: Record<string, unknown> = {}) =>
    (typeof message === "string" ? message : message.defaultMessage)
      .replace(/\{count, plural, one \{[^}]*\} other \{([^}]*)\}\}/g, (_m, other: string) =>
        other.replace("#", String(values.count)),
      )
      .replace(/\{(\w+)\}/g, (_m, key: string) => String(values[key] ?? `{${key}}`));
  return {
    ...(await importOriginal<typeof import("@/lib/i18n")>()),
    useI18n: () => ({
      t: format,
      formatDateTime: (value: string) => `at ${value}`,
      formatNumber: (value: number) => String(value),
    }),
  };
});

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  apiFetch,
}));

import { ApiRequestError } from "@/api/client";
import { PublicValueSourceMenu } from "@/modules/app-workspace/PublicValueSourceMenu";
import type { PublicAppTransport } from "@/modules/app-workspace/publicAppBridge";
import { publicHistoryReader } from "@/modules/app-workspace/publicValueHistory";
import { ValueHistoryPanel } from "./ValueHistoryPanel";
import type {
  HistoryEvent,
  HistoryReader,
  RecordSetBatch,
  RecordSetHistory,
  ValueHistory,
} from "./valueHistoryApi";
import { lodgeHistoryReader } from "./valueHistoryApi";
import { causeText, changeText, upstreamLines } from "./valueHistoryText";

const RECORD = "22222222-2222-4222-8222-222222222222";
const OTHER = "33333333-3333-4333-8333-333333333333";
const t = (message: string | { defaultMessage: string }, values: Record<string, unknown> = {}) =>
  (typeof message === "string" ? message : message.defaultMessage).replace(
    /\{(\w+)\}/g,
    (_m, key: string) => String(values[key]),
  );

function event(overrides: Partial<HistoryEvent>): HistoryEvent {
  return {
    at: "2026-12-01T10:00:00Z",
    kind: "source_change",
    value: 450,
    value_known: true,
    previous_value: 300,
    previous_known: true,
    cause: null,
    source: null,
    note: null,
    ...overrides,
  };
}

function history(overrides: Partial<ValueHistory> = {}): ValueHistory {
  return {
    target: { kind: "entity", id: RECORD, property: "amount", name: "A1" },
    current: { value: 450, known: true },
    events: [
      event({
        cause: {
          kind: "mapping_run",
          run_id: "run-2",
          at: "2026-12-01T10:00:00Z",
          triggered_by: null,
          mapping: { id: "m", name: "Invoice (sheet)", version: 1, edited_at: null },
          source: {
            table_id: "t",
            name: "Invoices sheet",
            committed_at: null,
            row_count: 2,
            previous_committed_at: null,
            same_version: false,
            first_read: false,
          },
          edits: [],
          changed_inputs: [],
          withheld: true,
          cut_short: false,
        },
      }),
      event({
        kind: "manual_edit",
        value: null,
        value_known: false,
        previous_known: false,
        cause: { kind: "manual_edit", by: { id: null, name: null }, replaced_a_value: true },
      }),
    ],
    sources: [],
    next_cursor: "page-2",
    truncated: {},
    withheld: false,
    ...overrides,
  };
}

function batch(overrides: Partial<RecordSetBatch> = {}): RecordSetBatch {
  return {
    key: "removed|u|2026-12-01T10:00",
    at: "2026-12-01T10:00:00Z",
    entered_count: 0,
    left_count: 2,
    entered: [],
    left: [{ id: OTHER, name: "Ben Moved", counted_now: false }],
    count_before: 3,
    count_after: 1,
    cause: { kind: "removed", by: { id: "u", name: "Mark" } },
    ...overrides,
  };
}

function setHistory(): RecordSetHistory {
  return { types: ["invoice"], count_now: 1, as_of: "2026-12-02T00:00:00Z", batches: [batch()], next_cursor: null };
}

function reader(overrides: Partial<HistoryReader> = {}): HistoryReader {
  return {
    value: vi.fn(async (_ref, cursor) =>
      cursor
        ? history({ events: [event({ at: "2026-11-01T00:00:00Z", value: 300, previous_value: 120 })], next_cursor: null })
        : history(),
    ),
    records: vi.fn(async () => setHistory()),
    batch: vi.fn(async () => ({ records: [{ id: "44444444-4444-4444-8444-444444444444", name: "Cy Later", counted_now: false }], total: 2, next_offset: null })),
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.ResizeObserver = class {
    observe() {}
    disconnect() {}
    unobserve() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function render(element: ReturnType<typeof createElement>) {
  await act(async () => root.render(element));
  await settle();
}

function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find(
    (item) => item.textContent === label || item.getAttribute("aria-label") === label,
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

async function click(label: string) {
  await act(async () => button(label).click());
  await settle();
}

describe("value history text", () => {
  it("says what changed and who or what changed it, never inventing a lost value", () => {
    const [synced, edited] = history().events as [HistoryEvent, HistoryEvent];
    expect(changeText(synced, t)).toBe("300 → 450");
    expect(causeText(synced.cause, t)).toBe("Synced from Invoices sheet");
    expect(upstreamLines(synced.cause, t)).toEqual([
      "Invoices sheet changed since the previous sync",
      "Other upstream changes aren't shared with you",
    ]);
    expect(changeText(edited, t)).toBe("Changed (the earlier value isn't kept)");
    expect(causeText(edited.cause, t)).toBe("Edited by Someone");
    expect(causeText(null, t)).toBe("Not recorded");
  });
});

describe("ValueHistoryPanel", () => {
  it("lists a value's changes newest first and loads older ones on demand", async () => {
    const read = reader();
    await render(
      createElement(ValueHistoryPanel, {
        reader: read,
        target: { kind: "value", ref: { entityId: RECORD, property: "amount" } },
        title: "amount",
        subtitle: "A1",
        onBack: null,
      }),
    );

    const rows = () => [...document.querySelectorAll("ol > li")].map((item) => item.textContent ?? "");
    expect(rows()[0]).toContain("300 → 450");
    expect(rows()[0]).toContain("Synced from Invoices sheet");
    expect(rows()[1]).toContain("Edited by Someone");
    await click("Load older changes");
    expect(read.value).toHaveBeenLastCalledWith({ entityId: RECORD, property: "amount" }, "page-2", expect.anything());
    expect(rows()[2]).toContain("120 → 300");
    expect(document.body.textContent).not.toContain("Load older changes");
  });

  it("says a value the reader may not read is not shared, and nothing else", async () => {
    await render(
      createElement(ValueHistoryPanel, {
        reader: reader({ value: vi.fn(async () => null) }),
        target: { kind: "value", ref: { entityId: RECORD, property: "amount" } },
        title: "amount",
        onBack: null,
      }),
    );

    expect(document.body.textContent).toContain("This value's history isn't shared with you.");
  });

  it("shows a counted set's changes and pages the records one change removed", async () => {
    const read = reader();
    await render(
      createElement(ValueHistoryPanel, {
        reader: read,
        target: { kind: "records", entityIds: [RECORD] },
        title: "Derived from 1 value",
        onBack: null,
      }),
    );

    expect(document.body.textContent).toContain("Visible records · 1 (invoice)");
    expect(document.body.textContent).toContain("3 → 1");
    expect(document.body.textContent).toContain("Removed by Mark");
    expect(document.body.textContent).toContain("2 removed");
    expect(document.body.textContent).not.toContain("Ben Moved");
    await act(async () => document.querySelector<HTMLButtonElement>("ol button")!.click());
    expect(document.body.textContent).toContain("Ben Moved");
    await click("Show 1 more");
    expect(read.batch).toHaveBeenCalledWith(
      [RECORD], "removed|u|2026-12-01T10:00", "left", 1, "2026-12-02T00:00:00Z", expect.anything(),
    );
    expect(document.body.textContent).toContain("Cy Later");
    expect(read.value).not.toHaveBeenCalled();
    await act(async () => document.querySelector<HTMLButtonElement>("button[aria-expanded=false]")!.click());
    expect(read.value).toHaveBeenCalledWith({entityId: OTHER}, null, expect.anything());
    await click("All changes");
    expect(document.body.textContent).not.toContain("Cy Later");
  });
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function transport(send: (path: string, init?: RequestInit) => Promise<Response>): PublicAppTransport {
  return { send: vi.fn(send) } as unknown as PublicAppTransport;
}

describe("published app history", () => {
  it("reads with the viewer's credential and treats a refusal as not shared", async () => {
    const viewer = transport(async (path) => (path.includes(OTHER) ? json({ detail: "x" }, 404) : json(history())));
    const read = publicHistoryReader(viewer);
    const signal = new AbortController().signal;

    expect(await read.value({ entityId: OTHER, property: "amount" }, null, signal)).toBeNull();
    expect((await read.value({ relationshipId: RECORD }, "next", signal))?.target.id).toBe(RECORD);
    expect(viewer.send).toHaveBeenLastCalledWith(`/value-history?cursor=next&relationship_id=${RECORD}`, { signal });
  });

  it("opens a value's History from the published app's menu", async () => {
    const viewer = transport(async (path) => {
      if (path.startsWith("/value-history")) return json(history({ next_cursor: null }));
      return json({ name: "A1", sources: [], next_cursor: null, lineage: [], withheld: false });
    });
    await render(
      createElement(PublicValueSourceMenu, {
        request: { x: 10, y: 10, refs: [{ entityId: RECORD, property: "amount" }], derived: false },
        transport: viewer,
        onClose: () => undefined,
      }),
    );

    await click("History");

    expect(viewer.send).toHaveBeenCalledWith(
      `/value-history?property_name=amount&entity_id=${RECORD}`,
      expect.anything(),
    );
    expect(document.body.textContent).toContain("300 → 450");
    await click("Back");
    expect(document.body.textContent).toContain("History");
  });

  it("opens a derived value's record history from the published app's menu", async () => {
    const viewer = transport(async (path) => {
      if (path === "/value-history/records") return json(setHistory());
      if (path !== "/value-breakdown") throw new Error("Unexpected request " + path);
      return json({
        contributors: { total: 2, shown: 2, hidden: 0, deleted: 0 },
        reads: [], types: [], measure: null, dimensions: [], fields: [],
        filtered: 2, filtered_total: null,
        records: { items: [], total: 0, offset: 0, has_more: false },
      });
    });
    await render(
      createElement(PublicValueSourceMenu, {
        request: { x: 10, y: 10, refs: [{ entityId: RECORD }, { entityId: OTHER }], derived: true },
        transport: viewer,
        onClose: () => undefined,
      }),
    );

    await click("History of these records");

    const [, init] = (viewer.send as ReturnType<typeof vi.fn>).mock.calls.find(
      ([path]) => path === "/value-history/records",
    ) as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ entity_ids: [RECORD, OTHER], cursor: null });
    expect(document.body.textContent).toContain("Removed by Mark");
  });
});

describe("signed-in history reads", () => {
  it("reads a record, a relationship and a counted set, and treats refusals as not shared", async () => {
    const signal = new AbortController().signal;
    apiFetch.mockResolvedValue(history());

    await lodgeHistoryReader.value({ entityId: RECORD, property: "amount" }, null, signal);
    await lodgeHistoryReader.value({ relationshipId: OTHER }, null, signal);
    await lodgeHistoryReader.records([RECORD], "c1", signal);

    expect(apiFetch.mock.calls.map(([path]) => path)).toEqual([
      `/ontology/entities/${RECORD}/history?property_name=amount`,
      `/ontology/relationships/${OTHER}/history`,
      "/ontology/value-history/records",
    ]);
    expect(JSON.parse(apiFetch.mock.calls[2][1].body)).toEqual({ entity_ids: [RECORD], cursor: "c1" });
    apiFetch.mockRejectedValueOnce(new ApiRequestError({ status: 404, message: "History not found" }));
    expect(await lodgeHistoryReader.value({ entityId: OTHER }, null, signal)).toBeNull();
    apiFetch.mockRejectedValueOnce(new ApiRequestError({ status: 500, message: "Boom" }));
    await expect(lodgeHistoryReader.records([RECORD], null, signal)).rejects.toThrow("Boom");
  });
});
