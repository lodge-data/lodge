// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn() }));
const graph = vi.hoisted(() => ({ props: null as unknown }));
// React Flow does not lay out in jsdom; the graph's own tests cover drawing.
vi.mock("../AssetLineageGraph", () => ({
  AssetLineageGraph: (props: unknown) => {
    graph.props = props;
    return null;
  },
}));
// Whether a table is held needs the signed-in person's access settings; these
// tests read as someone who sees none, so nothing reads as held.
vi.mock("@/modules/admin/dataAccess/useHeldItems", () => ({
  useHeldItems: () => new Set<string>(),
}));
vi.mock("@/api/client", () => ({
  apiFetch: mocks.apiFetch,
  readIdentityKey: (path: string) => path,
}));
vi.mock("@/lib/i18n", async (importOriginal) => {
  // Enough ICU for the menu's strings: {valueN}, names inside a plural, and
  // plural's two arms.
  const format = (
    message: string | { defaultMessage: string },
    values: Record<string, unknown> = {},
  ) =>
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
      formatNumber: (value: number | null | undefined) =>
        value === null || value === undefined ? "" : value.toLocaleString("en-US"),
      formatDateTime: (iso: string | null, options: { fallback?: string } = {}) =>
        iso ?? options.fallback ?? "",
    }),
    getActiveLocale: () => "en-US",
  };
});

import { invalidateApiReads } from "@/api/readScope";
import { ApiRequestError } from "@/api/response";
import { ValueSourceMenu } from "./ValueSourceMenu";
import { ValueSourceMenuProvider } from "./ValueSourceMenuProvider";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const MAYA = "22222222-2222-4222-8222-222222222222";
const MERGED = "33333333-3333-4333-8333-333333333333";
const ROSTER = "44444444-4444-4444-8444-444444444444";
const RECRUITING = "55555555-5555-4555-8555-555555555555";

function provenanceRecord(tableId: string, rowKey: string, entityId: string, fingerprint: string) {
  return {
    id: `${tableId}-${rowKey}`,
    value_fingerprint: fingerprint,
    status: "active",
    source: { kind: "datatable", id: tableId, locator: { row_key: rowKey }, breadcrumb: null },
    output: { kind: "entity", entity_id: entityId, relationship_id: null, locator: null, breadcrumb: null },
    mapping_id: `mapping-${tableId}`,
    source_columns: ["height_in"],
    identity_values: { email: "maya@example.com" },
    created_at: "2026-10-21T19:14:07",
  };
}

const upstream = {
  origin: { kind: "entity", id: MAYA, name: "Maya Okafor", project_id: PROJECT, depth: 0, accessible: true },
  nodes: [
    { kind: "datatable", id: ROSTER, name: "Roster Sheet", depth: 1, project_id: PROJECT, accessible: true },
    { kind: "datatable", id: RECRUITING, name: "Recruiting Sheet", depth: 1, project_id: PROJECT, accessible: true },
  ],
  edges: [],
  statuses: [],
  limits: { depth_limit_reached: false, node_limit_reached: false },
};

function respond(path: string, init?: RequestInit): unknown {
  if (path.includes("/upstream-evidence")) return upstream;
  if (path.includes("/properties/height_in/provenance")) {
    return {
      records: [
        provenanceRecord(ROSTER, "r1", MAYA, "fp-70"),
        provenanceRecord(RECRUITING, "r9", MERGED, "fp-71"),
      ],
      pagination: { has_more: false, next_cursor: null },
    };
  }
  if (path.includes("/properties/school/provenance")) {
    return { records: [provenanceRecord(ROSTER, "r1", MAYA, "fp-x")], pagination: { has_more: false } };
  }
  if (path.includes("/source-row")) return { first_row_index: path.includes(ROSTER) ? 2 : 0 };
  if (path.includes("/preview")) return { rows: [{ height_in: path.includes(ROSTER) ? 70 : 71 }] };
  if (path.startsWith("/ontology/entities/batch")) {
    const ids = JSON.parse(String(init?.body)).entity_ids as string[];
    return {
      items: ids.map((id) => ({ id, canonical_name: id === MAYA ? "Maya Okafor" : "Liam", properties: { height_in: 70 } })),
    };
  }
  if (path === `/ontology/entities/${MERGED}`) {
    return { id: MERGED, canonical_name: "Maya Okafor", properties: { height_in: 71 } };
  }
  if (path.startsWith("/ontology/value-breakdown")) return breakdown;
  throw new Error(`unexpected read ${path}`);
}

/** Two players' heights, as the signed-in breakdown read answers them. */
const breakdown = {
  contributors: { total: 2, shown: 2, hidden: 0, deleted: 0 },
  types: [{ key: "athlete", label: "Athlete", count: 2, total: 141 }],
  reads: [{ name: "height_in", label: "Height in", value_type: "number" }],
  measure: { name: "height_in", field: "prop:height_in", label: "Height in", total: 141, counted: 2, withheld: 0 },
  filtered: 2,
  filtered_total: 141,
  dimensions: [],
  fields: [{ name: "prop:height_in", label: "Height in", value_type: "number" }],
  records: {
    items: [
      { id: MERGED, kind: "entity", name: "Liam", type_label: "Athlete", property: "height_in", measure: 71, values: { "prop:height_in": 71 } },
      { id: MAYA, kind: "entity", name: "Maya Okafor", type_label: "Athlete", property: "height_in", measure: 70, values: { "prop:height_in": 70 } },
    ],
    total: 2,
    offset: 0,
    has_more: false,
  },
};

let root: Root;
let host: HTMLDivElement;
let resizeMenu: () => void;
const disconnect = vi.fn();
beforeEach(() => {
  // Each test answers the chain read its own way; none reuses another's.
  invalidateApiReads();
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => respond(path, init));
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resizeMenu = callback; }
    observe = vi.fn();
    disconnect = disconnect;
  });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  document.body.replaceChildren();
  mocks.apiFetch.mockReset();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  disconnect.mockClear();
});

async function settle() {
  for (let index = 0; index < 5; index += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

function dialog(): HTMLElement {
  const element = document.querySelector<HTMLElement>('[role="dialog"]');
  if (!element) throw new Error("menu is not open");
  return element;
}

function button(label: string): HTMLButtonElement {
  const match = [...dialog().querySelectorAll("button")].find((item) =>
    item.textContent?.startsWith(label),
  );
  if (!match) throw new Error(`no ${label} button in: ${dialog().textContent}`);
  return match;
}

async function render(refs: object[], derived = false, onClose = vi.fn(), point = { x: 5, y: 5 }) {
  await act(async () =>
    root.render(
      createElement(ValueSourceMenu, {
        request: { ...point, refs, derived } as never,
        projectId: PROJECT,
        onClose,
      }),
    ),
  );
  await settle();
  return onClose;
}

describe("ValueSourceMenu", () => {
  it("keeps its side of the point as a panel grows, scrolling instead of jumping", async () => {
    let height = 100;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(() =>
      ({ width: 320, height }) as DOMRect,
    );
    vi.stubGlobal("innerWidth", 1024);
    vi.stubGlobal("innerHeight", 768);
    await render([{ entityId: MAYA, property: "height_in" }], false, vi.fn(), { x: 1000, y: 500 });
    // More room above the point than below it: the menu grows upward from it.
    expect(dialog().style.left).toBe("696px");
    expect(dialog().style.bottom).toBe("268px");
    expect(dialog().style.maxHeight).toBe("492px");
    await act(async () => button("View source rows").click());
    height = 500;
    await act(async () => resizeMenu());
    expect(dialog().style.bottom).toBe("268px");
    expect(dialog().style.top).toBe("");
    height = 100;
    await act(async () => resizeMenu());
    expect(dialog().style.bottom).toBe("268px");
    await act(async () => root.unmount());
    expect(disconnect).toHaveBeenCalledOnce();
    root = createRoot(host);
  });

  it("dismisses after a source link is accepted by the workspace tabset", async () => {
    const onClose = await render([{ entityId: MAYA, property: "school" }]);
    const accept = (event: MouseEvent) => event.preventDefault();
    document.addEventListener("click", accept, true);
    try {
      const source = dialog().querySelector<HTMLAnchorElement>("a[data-lodge-source-link]");
      expect(source).not.toBeNull();
      await act(async () => source!.click());
      expect(onClose).toHaveBeenCalledOnce();
    } finally {
      document.removeEventListener("click", accept, true);
    }
  });

  it("offers source rows, lineage and why for a property with two sources", async () => {
    await render([{ entityId: MAYA, property: "height_in" }]);
    expect(dialog().textContent).toContain("height_in");
    expect(dialog().textContent).toContain("Maya Okafor");
    expect(button("View source rows").textContent).toContain("2 sources");

    await act(async () => button("View source rows").click());
    await settle();
    const links = [...dialog().querySelectorAll("a")];
    expect(links.map((link) => link.querySelector("span span")?.textContent)).toEqual(["Row 3", "Row 1"]);
    // Each row sits under the table it came from.
    const tables = [...dialog().querySelectorAll<HTMLElement>('[role="group"]')];
    expect(tables.map((group) => group.getAttribute("aria-label"))).toEqual(["Roster Sheet", "Recruiting Sheet"]);
    expect(tables[0]?.textContent).toContain("1 row");
    expect(tables[0]?.querySelector("a")).toBe(links[0]);
    expect(links[0]?.getAttribute("href")).toBe(
      `/projects/${PROJECT}/tables/${ROSTER}/open#locator=${encodeURIComponent(JSON.stringify({ row_key: "r1", columns: ["height_in"] }))}`,
    );
    expect(links.every((link) => link.target === "_blank" && link.rel.includes("noopener"))).toBe(true);
    expect(dialog().textContent).toContain("height_in: 71");
  });

  it.each([
    ["intake_completed_date", null, "No value yet", "This value is empty. Nothing has set it yet, so it has no source."],
    ["intake_notes", "   ", "No value yet", "This value is empty. Nothing has set it yet, so it has no source."],
    ["nickname", "May", "None recorded", "No source was recorded for this value."],
  ])("tells a %s with no source whether anything set it", async (property, value, detail, why) => {
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.includes(`/properties/${property}/provenance`)) {
        return { records: [], pagination: { has_more: false, next_cursor: null } };
      }
      if (path.startsWith("/ontology/entities/batch")) {
        return { items: [{ id: MAYA, canonical_name: "Maya Okafor", properties: { [property]: value } }] };
      }
      if (path.includes(`/assets/entity/${MAYA}/lineage`)) return { origin: upstream.origin, nodes: [], edges: [] };
      return respond(path, init);
    });
    await render([{ entityId: MAYA, property }]);
    expect(button("View source row").textContent).toContain(detail);
    expect(button("View source row").disabled).toBe(true);

    await act(async () => button("Why this value").click());
    await settle();
    expect(dialog().textContent).toContain(why);
    expect(dialog().textContent).not.toContain("0 sources");
  });

  it("says an empty value's trail is empty because nothing set it", async () => {
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.includes("/properties/intake_completed_date/provenance")) {
        return { records: [], pagination: { has_more: false, next_cursor: null } };
      }
      if (path.includes(`/assets/entity/${MAYA}/lineage`)) return { origin: upstream.origin, nodes: [], edges: [] };
      return respond(path, init);
    });
    await render([{ entityId: MAYA, property: "intake_completed_date" }]);
    await act(async () => button("Show lineage").click());
    await settle();
    const lineage = document.querySelector<HTMLElement>('[data-testid="value-lineage-dialog"]');
    expect(lineage?.textContent).toContain("This value is empty. Nothing has set it yet, so it has no source.");
    expect(lineage?.textContent).not.toContain("not read from a table row");
  });

  it("opens the value's lineage as the lineage graph, scoped to what feeds it", async () => {
    const node = (kind: string, id: string, name: string, depth: number) => ({
      kind, id, name, depth, project_id: PROJECT, accessible: true, avatar_url: null,
    });
    const link = (up: [string, string], down: [string, string]) => ({
      id: `${up[1]}->${down[1]}`,
      upstream_kind: up[0], upstream_id: up[1], downstream_kind: down[0], downstream_id: down[1],
      edge_type: "derived_from", edge_count: 1, has_locator_provenance: false, granular_edge_sample_id: null,
    });
    const copies = ["f-1", "f-2", "f-3"];
    const chain = {
      origin: node("entity", MAYA, "Maya Okafor", 0),
      nodes: [
        node("entity", MAYA, "Maya Okafor", 0),
        node("datatable", ROSTER, "Roster Sheet", 1),
        node("datatable", "t-rows", "Client rows", 2),
        node("datatable", "t-tab", "Roster tab", 3),
        ...copies.map((id) => node("file", id, "Roster.xlsx", 4)),
        node("connector", "c-sheet", "Roster Google Sheet", 5),
        // Feeds the record, not this value.
        node("datatable", "t-other", "Other sheet", 1),
      ],
      edges: [
        link(["datatable", ROSTER], ["entity", MAYA]),
        link(["datatable", "t-rows"], ["datatable", ROSTER]),
        link(["datatable", "t-tab"], ["datatable", "t-rows"]),
        ...copies.map((id) => link(["file", id], ["datatable", "t-tab"])),
        ...copies.map((id) => link(["connector", "c-sheet"], ["file", id])),
        link(["datatable", "t-other"], ["entity", MAYA]),
      ],
    };
    const reads: string[] = [];
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      reads.push(path);
      if (path.includes("/upstream-evidence")) {
        return { ...upstream, edges: [{ ...link(["datatable", ROSTER], ["entity", MAYA]), locator: null }] };
      }
      if (path.startsWith(`/assets/entity/${MAYA}/lineage`)) return chain;
      if (path.startsWith(`/tables/${ROSTER}?`)) return { display_name: "Roster Sheet", connector_config_id: null };
      if (path.startsWith(`/tables/${ROSTER}/transactions`)) return [];
      if (path === `/tables/${ROSTER}/derived-from`) return { sources: [], withheld_count: 0 };
      if (path.includes("/ontology/tabular/mappings")) return [];
      // A record whose name no row recorded, so it keeps what feeds it.
      if (path.includes("/properties/canonical_name/provenance")) {
        return { records: [], pagination: { has_more: false, next_cursor: null } };
      }
      return respond(path, init);
    });
    const onClose = await render([{ entityId: MAYA }]);
    expect(reads).toContain(`/assets/entity/${MAYA}/lineage?direction=upstream&full=true`);
    await act(async () => button("Show lineage").click());
    await settle();

    const lineageDialog = document.querySelector<HTMLElement>('[data-testid="value-lineage-dialog"]');
    expect(lineageDialog?.textContent).toContain("Where Maya Okafor comes from");
    // The source trail opens first; a record with no row source says so.
    expect(lineageDialog?.textContent).toContain("it has no source trail");
    // The menu gives way to the dialog instead of sitting on top of it.
    expect(dialog().className).toContain("hidden");
    await act(async () =>
      document.querySelector<HTMLElement>('[data-testid="value-lineage-view-lineage"]')!.click(),
    );
    await settle();
    const props = graph.props as {
      originKind: string;
      originId: string;
      upstream: { nodes: { kind: string; id: string }[] };
      markOriginalSources: boolean;
    };
    expect([props.originKind, props.originId]).toEqual(["entity", MAYA]);
    expect(props.markOriginalSources).toBe(true);
    expect(props.upstream.nodes.map((item) => `${item.kind}:${item.id}`).sort()).toEqual(
      [
        `datatable:${ROSTER}`,
        "datatable:t-rows",
        "datatable:t-tab",
        ...copies.map((id) => `file:${id}`),
        "connector:c-sheet",
      ].sort(),
    );
    // A resize, such as the graph going full screen, keeps the dialog open.
    await act(async () => window.dispatchEvent(new Event("resize")));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("follows a value's row back through a transform to the spreadsheet cell", async () => {
    const SYNCED = "66666666-6666-4666-8666-666666666666";
    const SHEET_URL = "https://docs.google.com/spreadsheets/d/sheet-file-id/edit#gid=917";
    const origin = (table: string, name: string, extra: Record<string, unknown>) => ({
      table: { id: table, name },
      transaction_id: `tx-${table}`,
      found: true,
      producer: null,
      sheet: null,
      sources: { status: "not_recorded", reason: null, total: 0, listed: 0, withheld: 0, unnamed: 0, rows: [], next_offset: null, inputs: [] },
      ...extra,
    });
    let finishSheetRead!: () => void;
    const waitingForSheet = new Promise<void>((resolve) => {
      finishSheetRead = resolve;
    });
    const reads: string[] = [];
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      reads.push(path);
      if (path.startsWith(`/tables/${ROSTER}/row-origin`)) {
        return origin(ROSTER, "Roster master", {
          producer: { kind: "transform", id: "t-1", name: "Master roster", language: "sql" },
          row: { number: 3, row_id: "m-3", matching_rows: 1, cells: [{ column: "height_in", value: 70 }] },
          sources: {
            status: "recorded", reason: null, total: 1, listed: 1, withheld: 0, unnamed: 0, next_offset: null,
            rows: [{ table_id: SYNCED, table_name: "Roster - Team", transaction_id: "tx-s", row_id: "s-5" }],
            inputs: [{ table_id: SYNCED, table_name: "Roster - Team", contributed: true, rows: 1, unnamed_rows: 0 }],
          },
        });
      }
      if (path.startsWith(`/tables/${SYNCED}/row-origin`)) {
        await waitingForSheet;
        return origin(SYNCED, "Roster - Team", {
          producer: { kind: "connector", id: "c-1", name: "Roster drive", language: null },
          row: {
            number: 5, row_id: "s-5", matching_rows: 1,
            cells: [
              { column: "name", value: "Maya Okafor", address: "A7", url: `${SHEET_URL}&range=A7` },
              { column: "height", value: 70, address: "B7", url: `${SHEET_URL}&range=B7` },
            ],
          },
          sheet: {
            connector: { id: "c-1", name: "Roster drive", type: "google_drive" },
            file_id: "sheet-file-id", file_name: "Roster.xlsx", tab: "Team", tab_id: 917, row: 7,
            first_column: 1, file_url: "https://docs.google.com/spreadsheets/d/sheet-file-id/edit",
            tab_url: SHEET_URL, position_recorded: true,
          },
        });
      }
      if (path.includes(`/assets/entity/${MAYA}/lineage`)) return { origin: upstream.origin, nodes: [], edges: [] };
      return respond(path, init);
    });
    await render([{ entityId: MAYA, property: "height_in" }]);
    await act(async () => button("Show lineage").click());
    await settle();
    await settle();

    const lineage = document.querySelector('[data-testid="value-lineage-dialog"]');
    expect(lineage?.querySelector('[role="status"]')?.textContent).toContain(
      "Following the value back to its source...",
    );
    expect(lineage?.textContent).toContain("Roster master, row 3");
    expect(lineage?.textContent).not.toContain("The trail ends before a spreadsheet");
    await act(async () => finishSheetRead());
    await settle();
    expect(lineage?.textContent).not.toContain("Following the value back to its source...");

    const trail = document.querySelector<HTMLElement>('[data-testid="source-trail"]');
    const text = trail?.textContent ?? "";
    expect(reads.some((path) => path.startsWith(`/tables/${ROSTER}/row-origin?`) && path.includes("row_key=r1"))).toBe(true);
    expect(text).toContain("Roster.xlsx");
    expect(text).toContain("Row 7");
    expect(text).toContain("SQL transform Master roster");
    expect(text).toContain("Roster master, row 3");
    // The one cell holding the value links to that cell in the sheet.
    const row = document.querySelector<HTMLAnchorElement>('[data-testid="source-trail-sheet-row"] a');
    expect(row?.href).toBe(`${SHEET_URL}&range=B7`);
    // The headline names the starting cell; the sheet grid labels it by column letter.
    expect(text).toMatch(/Came from .*cell B7.* in Roster\.xlsx/);
    const grid = document.querySelector<HTMLElement>('[data-testid="source-trail-sheet-row"] table');
    expect(grid?.querySelector("thead")?.textContent).toContain("B");
    expect(grid?.querySelector("thead")?.textContent).toContain("height");
    expect(text).toContain("Synced by Roster drive");
  });

  it("follows a record tagged without a property to the row that named it", async () => {
    const reads: string[] = [];
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      reads.push(path);
      if (path.includes("/properties/canonical_name/provenance")) {
        return {
          records: [{ ...provenanceRecord(ROSTER, "r1", MAYA, "fp-name"), source_columns: ["name"] }],
          pagination: { has_more: false, next_cursor: null },
        };
      }
      if (path.startsWith(`/tables/${ROSTER}/row-origin`)) {
        return {
          table: { id: ROSTER, name: "Roster Sheet" },
          transaction_id: "tx-roster",
          found: true,
          producer: null,
          sheet: null,
          row: { number: 4, row_id: "r-4", matching_rows: 1, cells: [{ column: "name", value: "Maya Okafor" }] },
          sources: { status: "not_recorded", reason: null, total: 0, listed: 0, withheld: 0, unnamed: 0, rows: [], next_offset: null, inputs: [] },
        };
      }
      if (path.includes(`/assets/entity/${MAYA}/lineage`)) return { origin: upstream.origin, nodes: [], edges: [] };
      return respond(path, init);
    });
    await render([{ entityId: MAYA }]);
    // The one row that named it is linked straight from the menu.
    expect(dialog().textContent).toContain("View source rowRoster Sheet");
    await act(async () => button("Show lineage").click());
    await settle();
    await settle();

    const text = document.querySelector<HTMLElement>('[data-testid="source-trail"]')?.textContent ?? "";
    expect(reads.some((path) => path.startsWith(`/tables/${ROSTER}/row-origin?`) && path.includes("row_key=r1"))).toBe(true);
    expect(text).toContain("Roster Sheet, row 4");
    expect(text).not.toContain("it has no source trail");
  });

  it("tells a missing row apart from a row that failed to load", async () => {
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.includes(`/tables/${ROSTER}/source-row`)) {
        throw new ApiRequestError({ status: 410, message: "The source row could not be located." });
      }
      if (path.includes(`/tables/${RECRUITING}/source-row`)) {
        throw new ApiRequestError({ status: 500, message: "Storage unavailable" });
      }
      return respond(path, init);
    });
    await render([{ entityId: MAYA, property: "height_in" }]);
    await act(async () => button("View source rows").click());
    await settle();
    const text = dialog().textContent ?? "";
    expect(text).toContain("This row is not in the table's current version.");
    expect(text).toContain("The row could not be read: Storage unavailable");
  });

  it("explains a conflicting value with each source's value and the merged record", async () => {
    await render([{ entityId: MAYA, property: "height_in" }]);
    await act(async () => button("Why this value").click());
    await settle();
    const text = dialog().textContent ?? "";
    expect(text).toContain("Current value70");
    expect(text).toContain("2 sources recorded 2 different values.");
    expect(text).toContain("Merged with 1 other record");
    expect(text).toContain("height_in: 71");
  });

  it("links straight to the row when a value has one source", async () => {
    await render([{ entityId: MAYA, property: "school" }]);
    const link = dialog().querySelector("a");
    expect(link?.textContent).toContain("View source row");
    expect(link?.textContent).toContain("Roster Sheet");
    expect(link?.target).toBe("_blank");
  });

  it("breaks a derived value down as the signed-in person and opens a record", async () => {
    await render(
      [
        { entityId: MAYA, property: "height_in" },
        { entityId: MERGED, property: "height_in" },
      ],
      true,
    );
    const read = mocks.apiFetch.mock.calls.find(([path]) => String(path).startsWith("/ontology/value-breakdown"));
    expect(read?.[0]).toBe(`/ontology/value-breakdown?project_id=${PROJECT}`);
    expect(JSON.parse(String(read?.[1]?.body)).refs).toEqual([
      { entity_id: MAYA, property_names: ["height_in"] },
      { entity_id: MERGED, property_names: ["height_in"] },
    ]);
    expect(dialog().textContent).toContain("Computed by the app from Height in of 2 Athlete records");
    expect(dialog().textContent).toContain("Height in adds up to 141 over all 2 Athlete records.");

    await act(async () => button("Maya Okafor").click());
    await settle();
    expect(button("View source rows")).toBeTruthy();
    await act(async () => button("").click()); // Back
    await settle();
    expect(dialog().textContent).toContain("Computed by the app from Height in");
  });

  it("asks a signed-out viewer of a breakdown to sign in", async () => {
    mocks.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/ontology/value-breakdown")) {
        throw new ApiRequestError({ status: 401, message: "Session expired" });
      }
      return respond(path, init);
    });
    await render([{ entityId: MAYA, property: "height_in" }, { entityId: MERGED, property: "height_in" }], true);
    expect(dialog().textContent).toContain("Sign in to Lodge to see where this value came from.");
    expect(dialog().querySelector("a")?.getAttribute("href")).toBe("/login");
  });

  it("keeps the menu open under its table, and Escape closes only the table", async () => {
    const onClose = await render(
      [{ entityId: MAYA, property: "height_in" }, { entityId: MERGED, property: "height_in" }],
      true,
    );
    await act(async () => button("Open as table").click());
    await settle();
    const table = document.querySelector<HTMLElement>("[data-testid=value-breakdown-table]");
    expect(table?.querySelectorAll("tbody tr")).toHaveLength(2);

    await act(async () => table?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await settle();

    expect(onClose).not.toHaveBeenCalled();
    expect(document.querySelector("[data-testid=value-breakdown-table]")).toBeNull();
    expect(dialog().classList.contains("hidden")).toBe(false);
  });

  it("asks a viewer without a Lodge session to sign in", async () => {
    mocks.apiFetch.mockRejectedValue(new ApiRequestError({ status: 401, message: "Session expired" }));
    await render([{ entityId: MAYA, property: "height_in" }]);
    expect(dialog().textContent).toContain("Sign in to Lodge to see where this value came from.");
    expect(dialog().querySelector("button")).toBeNull();
  });

  it("takes focus from the app frame so Escape closes it, even while loading", async () => {
    mocks.apiFetch.mockImplementation(() => new Promise(() => {}));
    const onClose = await render([{ entityId: MAYA, property: "school" }]);
    expect(dialog().contains(document.activeElement)).toBe(true);
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })));
    expect(onClose).toHaveBeenCalled();
  });

  it("closes on a click outside it", async () => {
    const onClose = await render([{ entityId: MAYA, property: "school" }]);
    const backdrop = document.querySelector<HTMLElement>('[aria-hidden="true"].fixed');
    await act(async () => backdrop?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })));
    expect(onClose).toHaveBeenCalled();
  });
});

describe("ValueSourceMenuProvider", () => {
  async function rightClick(target: Element) {
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 9, clientY: 9 });
    await act(async () => target.dispatchEvent(event));
    await settle();
    return event;
  }

  it("opens for tagged values only and leaves editable fields their own menu", async () => {
    await act(async () =>
      root.render(
        createElement(
          ValueSourceMenuProvider,
          null,
          createElement("span", { id: "tagged", "data-lodge-entity": MAYA, "data-lodge-property": "school" }, "Ridge"),
          createElement("span", { id: "plain" }, "Plain"),
          createElement("input", { id: "field", "data-lodge-entity": MAYA }),
        ),
      ),
    );
    const plain = await rightClick(document.getElementById("plain") as Element);
    expect(plain.defaultPrevented).toBe(false);
    const field = await rightClick(document.getElementById("field") as Element);
    expect(field.defaultPrevented).toBe(false);
    expect(document.querySelector('[role="dialog"]')).toBeNull();

    const forged = document.createElement("span");
    forged.setAttribute("data-lodge-entity", "../../admin/users");
    document.body.append(forged);
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    await rightClick(forged);
    expect(warn).toHaveBeenCalledWith("Value menu request refused", "malformed");
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(mocks.apiFetch).not.toHaveBeenCalled();
    warn.mockRestore();

    const tagged = await rightClick(document.getElementById("tagged") as Element);
    expect(tagged.defaultPrevented).toBe(true);
    await vi.waitFor(() => expect(document.querySelector('[role="dialog"]')).not.toBeNull());
  });
});
