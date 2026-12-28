// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (importOriginal) => {
  const format = (message: string | { defaultMessage: string }, values: Record<string, unknown> = {}) =>
    (typeof message === "string" ? message : message.defaultMessage)
      .replace(/\{(\w+)\}/g, (match, key: string) => (key !== "count" && key in values ? String(values[key]) : match))
      .replace(/\{count, plural, one \{([^}]*)\} other \{([^}]*)\}\}/g, (_m, one: string, other: string) =>
        (values.count === 1 ? one : other).replace("#", String(values.count)),
      )
      .replace(/\{(\w+)\}/g, (_m, key: string) => String(values[key] ?? `{${key}}`));
  return {
    ...(await importOriginal<typeof import("@/lib/i18n")>()),
    useI18n: () => ({
      t: format,
      locale: "en-US",
      formatNumber: (value: number | null | undefined) => (value === null || value === undefined ? "" : value.toLocaleString("en-US")),
      formatDateTime: (value: string) => String(value),
      formatPercent: (value: number) => `${value * 100}%`,
    }),
  };
});

import type { PublicAppTransport } from "./publicAppBridge";
import type { PublicValueSource } from "./publicValueSource";
import type { BreakdownBody, ValueBreakdown } from "@/modules/lineage/valueSource/valueBreakdownApi";
import { PublicValueSourceMenu } from "./PublicValueSourceMenu";

const RECORD = "22222222-2222-4222-8222-222222222222";
const ROSTER = "44444444-4444-4444-8444-444444444444";

function source(overrides: Partial<PublicValueSource> = {}): PublicValueSource {
  return {
    name: "Jordan Reyes",
    sources: [
      {
        kind: "datatable",
        id: ROSTER,
        name: "Roster",
        row: { number: 4, cells: { name: "Jordan Reyes", school: "Central High" }, columns: ["school"] },
        connector: "Athletics Drive",
        file: null,
        page: null,
        quote: null,
      },
    ],
    next_cursor: null,
    lineage: [{ kind: "datatable", id: ROSTER, name: "Roster", depth: 1 }],
    withheld: false,
    ...overrides,
  };
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function transport(send: (path: string, init?: RequestInit) => Promise<Response>): PublicAppTransport {
  return {
    send: vi.fn(send),
    routes: { resolve: (method: string, path: string) => (method === "POST" ? path : null) },
  } as unknown as PublicAppTransport;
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

async function open(
  refs: { entityId?: string; property?: string }[],
  viewer: PublicAppTransport,
  derived = false,
  onClose: () => void = () => undefined,
) {
  await act(async () => {
    root.render(
      createElement(PublicValueSourceMenu, {
        request: { x: 10, y: 10, refs, derived },
        transport: viewer,
        onClose,
      }),
    );
  });
  await settle();
}

/** A record id per index, so each derived input is distinct. */
function invoice(index: number): string {
  return `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
}

/** What the server answers for ``body``: 30 open and paid invoices, one hidden. */
function breakdownFor(body: BreakdownBody): ValueBreakdown {
  const all = Array.from({ length: 30 }, (_, index) => ({
    id: invoice(index),
    kind: "entity" as const,
    name: `Invoice ${index}`,
    type_label: "Invoice",
    property: "amount",
    measure: 100 + index,
    values: { "prop:amount": 100 + index, state: index < 20 ? "Open" : "Paid" },
  }));
  const state = body.path.find((step) => step.dimension === "state")?.key;
  const current = state ? all.filter((item) => (state === "open" ? item.values.state === "Open" : item.values.state === "Paid")) : all;
  const listed = body.search ? current.filter((item) => item.name.includes(body.search as string)) : current;
  const page = listed.slice(body.offset, body.offset + body.limit);
  const sum = (items: typeof all) => items.reduce((total, item) => total + item.measure, 0);
  return {
    contributors: { total: 31, shown: 30, hidden: 1, deleted: 0 },
    types: [{ key: "invoice", label: "Invoice", count: 30, total: sum(all) }],
    reads: [
      { name: "amount", label: "Amount", value_type: "number" },
      { name: "due_date", label: "Due date", value_type: "date" },
    ],
    measure: { name: "amount", field: "prop:amount", label: "Amount", total: sum(all), counted: 30, withheld: 0 },
    filtered: current.length,
    filtered_total: sum(current),
    dimensions: state
      ? []
      : [
          {
            id: "state",
            label: "Status",
            kind: "state",
            groups: [
              { key: "open", label: "Open", count: 20, total: sum(all.slice(0, 20)) },
              { key: "paid", label: "Paid", count: 10, total: sum(all.slice(20)) },
            ],
          },
        ],
    fields: [
      { name: "prop:amount", label: "Amount", value_type: "number" },
      { name: "state", label: "Status", value_type: "text" },
    ],
    records: { items: page, total: listed.length, offset: body.offset, has_more: body.offset + page.length < listed.length },
  };
}

/** Answers breakdown reads from ``breakdownFor`` and every other read with a source. */
function breakdownTransport() {
  return transport(async (path, init) =>
    path === "/value-breakdown" ? json(breakdownFor(JSON.parse(String(init?.body)) as BreakdownBody)) : json(source()),
  );
}

function bodies(viewer: PublicAppTransport): BreakdownBody[] {
  return vi
    .mocked(viewer.send)
    .mock.calls.filter(([path]) => path === "/value-breakdown")
    .map(([, init]) => JSON.parse(String(init?.body)) as BreakdownBody);
}

/** Every input of a 30-invoice total, each read for amount and due date. */
const INVOICE_REFS = Array.from({ length: 30 }, (_, index) => [
  { entityId: invoice(index), property: "amount" },
  { entityId: invoice(index), property: "due_date" },
]).flat();

async function press(target: HTMLElement) {
  await act(async () => {
    target.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    target.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    target.click();
  });
  await settle();
}

function buttonStarting(text: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find((item) => item.textContent?.startsWith(text));
  if (!found) throw new Error(`No button starting ${text}`);
  return found;
}

function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find((item) => item.textContent === label);
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

describe("PublicValueSourceMenu", () => {
  it("reads through the publication with the viewer's credential and links nowhere", async () => {
    const viewer = transport(async () => json(source()));

    await open([{ entityId: RECORD, property: "school" }], viewer);

    expect(viewer.send).toHaveBeenCalledWith(
      `/value-source?entity_id=${RECORD}&property_name=school`,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    const text = document.body.textContent ?? "";
    expect(text).toContain("Roster");
    expect(text).toContain("Athletics Drive");
    expect(text).toContain("Row 4");
    expect(text).toContain("Central High");
    expect(text).not.toContain("aren't shared");
    expect(document.querySelectorAll("a")).toHaveLength(0);
  });

  it("shows the cell a value was read from, its sheet, and the whole row only on request", async () => {
    const sheet = "https://docs.google.com/spreadsheets/d/abc123";
    const row = {
      number: 1107,
      cells: { record_kind: "invoice", payment_status_source: "OVERDUE", source_urls: sheet, conference: null },
      columns: ["payment_status_source"],
    };
    const [item] = source().sources;
    const viewer = transport(async () =>
      json(source({ sources: [{ ...item!, connector: null, file: `transform:${ROSTER}`, row }] })),
    );

    await open([{ entityId: RECORD, property: "payment_status_source" }], viewer);

    const text = () => document.body.textContent ?? "";
    expect(text()).toContain("Payment status source");
    expect(text()).toContain("OVERDUE");
    expect(text()).not.toContain("transform:");
    expect(text()).not.toContain("Record kind");
    const link = document.querySelector("a");
    expect(link?.textContent).toBe("Open Google Sheet");
    expect(link?.getAttribute("href")).toBe(sheet);
    expect(link?.getAttribute("rel")).toBe("noopener noreferrer");

    await press(button("Show the whole row"));

    expect(text()).toContain("Record kind");
    expect(text()).not.toContain("Conference");
  });

  it("lists what is upstream only under Show lineage, and goes back", async () => {
    const lineage = [
      { kind: "datatable", id: ROSTER, name: "Roster", depth: 1 },
      { kind: "datatable", id: RECORD, name: "Spring intake", depth: 2 },
    ];
    await open([{ entityId: RECORD, property: "school" }], transport(async () => json(source({ lineage }))));
    expect(document.querySelectorAll("ol li")).toHaveLength(0);

    await press(buttonStarting("Show lineage"));
    expect([...document.querySelectorAll("ol li")].map((step) => step.textContent)).toEqual([
      expect.stringContaining("Roster"),
      expect.stringContaining("Spring intake"),
    ]);

    await press(document.querySelector<HTMLElement>('[aria-label="Back"]')!);
    expect(document.body.textContent).toContain("Central High");
  });

  it("says when something was withheld without naming it", async () => {
    const viewer = transport(async () => json(source({ withheld: true })));

    await open([{ entityId: RECORD, property: "school" }], viewer);

    expect(document.body.textContent).toContain("Some sources aren't shared with you.");
  });

  it("treats a refused value as not shared", async () => {
    const viewer = transport(async () => json({ detail: "Not found" }, 404));

    await open([{ entityId: RECORD, property: "salary" }], viewer);

    expect(document.body.textContent).toContain("This value isn't shared with you.");
    expect(document.body.textContent).not.toContain("Not found");
  });

  it("breaks a derived value down through the publication, each record read once", async () => {
    const viewer = breakdownTransport();

    await open(INVOICE_REFS, viewer, true);

    const [first] = bodies(viewer);
    expect(first.refs).toHaveLength(30);
    expect(first.refs[0]).toEqual({ entity_id: invoice(0), property_names: ["amount", "due_date"] });
    expect(first).toMatchObject({ path: [], sort: "impact", order: "desc", offset: 0, limit: 25 });
    const text = document.body.textContent ?? "";
    expect(text).toContain("Computed by the app from Amount and Due date of 30 Invoice records");
    expect(text).toContain("1 record you can't see is not counted here.");
    expect(text).toContain("Open");
    expect(text).toContain("Paid");
    expect(text).toContain("Invoice 0");
    expect(document.querySelectorAll("a")).toHaveLength(0);
  });

  it("says the app's own description of how it computed the value", async () => {
    await act(async () => {
      root.render(
        createElement(PublicValueSourceMenu, {
          request: { x: 10, y: 10, refs: INVOICE_REFS, derived: true, label: "$2,490", how: { op: "sum", measure: "amount", where: "status is open" } },
          transport: breakdownTransport(),
          onClose: () => undefined,
        }),
      );
    });
    await settle();

    expect(document.body.textContent).toContain("Sum of Amount over 30 Invoice records where status is open");
  });

  it("says when the shown value is not the plain sum of its inputs", async () => {
    await act(async () => {
      root.render(
        createElement(PublicValueSourceMenu, {
          request: { x: 10, y: 10, refs: INVOICE_REFS, derived: true, value: 2190, label: "$2,190" },
          transport: breakdownTransport(),
          onClose: () => undefined,
        }),
      );
    });
    await settle();

    const text = document.body.textContent ?? "";
    expect(text).toContain("Amount adds up to 3,435 over all 30 Invoice records.");
    expect(text).toContain("The app shows $2,190, so it counted only some of these");
  });

  it("drills into a group and back without closing", async () => {
    const onClose = vi.fn();
    const viewer = breakdownTransport();
    await open(INVOICE_REFS, viewer, true, onClose);

    await press(buttonStarting("Open"));

    expect(bodies(viewer).at(-1)?.path).toEqual([{ dimension: "state", key: "open" }]);
    expect(document.body.textContent).toContain("2,190 Amount over 20 Invoice records");
    expect(document.querySelector("nav")?.textContent).toContain("All/Open");

    await press(button("All"));

    expect(bodies(viewer).at(-1)?.path).toEqual([]);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("opens a record's own sources from the breakdown, read for the measure", async () => {
    const viewer = breakdownTransport();
    await open(INVOICE_REFS, viewer, true);

    await press(buttonStarting("Invoice 3"));

    expect(viewer.send).toHaveBeenCalledWith(
      `/value-source?entity_id=${invoice(3)}&property_name=amount`,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(document.body.textContent).toContain("Roster");
  });

  it("stays open on Show more and reads the next page", async () => {
    const onClose = vi.fn();
    const viewer = breakdownTransport();
    await open(INVOICE_REFS, viewer, true, onClose);
    const rows = () => [...document.querySelectorAll("li button")].filter((item) => item.textContent?.startsWith("Invoice "));
    expect(rows()).toHaveLength(25);

    await press(button("Show 5 more"));

    expect(onClose).not.toHaveBeenCalled();
    expect(bodies(viewer).at(-1)).toMatchObject({ offset: 25, limit: 25 });
    expect(rows()).toHaveLength(30);
  });

  it("opens the records as a table and a row as its own menu", async () => {
    const viewer = breakdownTransport();
    await open(INVOICE_REFS, viewer, true);

    await press(buttonStarting("Open as table"));

    const table = document.querySelector("[data-testid=value-breakdown-table]");
    expect(table?.querySelectorAll("tbody tr")).toHaveLength(30);
    expect(bodies(viewer).at(-1)).toMatchObject({ limit: 100, offset: 0 });
    expect(document.querySelector<HTMLElement>("[role=dialog].fixed")?.classList.contains("hidden")).toBe(true);

    await press(buttonStarting("Status"));
    expect(bodies(viewer).at(-1)).toMatchObject({ sort: "field:state", order: "asc" });

    const row = [...(table?.querySelectorAll("tbody button") ?? [])].find((item) => item.textContent === "Invoice 3");
    await press(row as HTMLElement);

    expect(document.querySelector("[data-testid=value-breakdown-table]")).toBeNull();
    expect(viewer.send).toHaveBeenCalledWith(`/value-source?entity_id=${invoice(3)}&property_name=amount`, expect.anything());
  });

  it("shows a failed read with a retry and no Lodge sign-in", async () => {
    let fail = true;
    const viewer = transport(async (path, init) => {
      if (fail) return json({ detail: "Session expired" }, 401);
      return path === "/value-breakdown" ? json(breakdownFor(JSON.parse(String(init?.body)) as BreakdownBody)) : json(source());
    });
    await open(INVOICE_REFS, viewer, true);

    expect(document.body.textContent).toContain("Session expired");
    expect(document.querySelectorAll("a")).toHaveLength(0);

    fail = false;
    await press(button("Try again"));

    expect(document.body.textContent).toContain("Invoice 0");
  });

  it("focuses the menu itself on open and walks it with the arrow keys", async () => {
    await open(INVOICE_REFS, breakdownTransport(), true);

    const menu = document.activeElement as HTMLElement;
    expect(menu.getAttribute("role")).toBe("dialog");

    await act(async () => {
      menu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    });

    expect(document.activeElement?.hasAttribute("data-menu-item")).toBe(true);
  });

  it("closes on a press outside the menu", async () => {
    const onClose = vi.fn();
    await open(INVOICE_REFS, breakdownTransport(), true, onClose);

    const backdrop = document.querySelector<HTMLElement>("[aria-hidden].fixed.inset-0");
    await act(async () => {
      backdrop?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    });

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
