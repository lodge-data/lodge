// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type {
  AppData,
  AppDataSource,
  AppDataType,
} from "@/modules/app-workspace/appData";

const api = vi.hoisted(() => ({
  fetchAppDataUsage: vi.fn(),
  fetchAppDirectSources: vi.fn(),
  fetchAppTypeSources: vi.fn(),
  fetchAppSourceHistory: vi.fn(),
}));
vi.mock("@/modules/app-workspace/appData", async (original) => ({
  ...(await original<typeof import("@/modules/app-workspace/appData")>()),
  ...api,
}));

import { assetInfoPath } from "@/modules/workspace/useOpenAsset";
import { AppDataPage } from "./AppDataPage";

function person(overrides: Partial<AppDataType> = {}): AppDataType {
  return {
    kind: "entity_type",
    name: "person",
    display_name: "Person",
    description: "Someone on the roster",
    icon: "user",
    color: "#2563eb",
    record_count: 1234,
    link_from: null,
    link_to: null,
    in_code: true,
    last_read_at: "2026-11-15T10:00:00Z",
    properties: [
      {
        name: "team_name",
        display_name: "Team name",
        in_code: true,
        last_read_at: null,
      },
    ],
    sources: [
      {
        mapping_id: "mapping-1",
        mapping_name: "People from roster",
        refreshed_at: "2026-11-12T09:30:00Z",
        refresh_paused: false,
        table: {
          id: "table-1",
          name: "Players tab",
          row_count: 42,
          refreshed_at: null,
          source_path: "Roster/Players",
        },
        origins: [
          {
            kind: "connector",
            id: "conn-1",
            name: "Roster spreadsheet",
            detail: "Roster/Players",
            refreshed_at: "2026-11-10T08:00:00Z",
            depth: 1,
            feeds: ["table-1"],
            connector_type: "google_sheets",
          },
          {
            kind: "spreadsheet_workspace",
            id: "sheet-1",
            name: "Roster edits",
            detail: null,
            refreshed_at: null,
            depth: 2,
            feeds: ["conn-1"],
            connector_type: null,
          },
        ],
        withheld_origins: 1,
        updating_origins: 0,
        layout_problem: null,
        table_access_updating: false,
      },
    ],
    withheld_sources: 0,
    alerts: [
      {
        kind: "freshness",
        label: "Players tab",
        reason: "Newer source data has not reached this table.",
        occurred_at: null,
      },
    ],
    ...overrides,
  };
}

function report(overrides: Partial<AppData> = {}): AppData {
  return {
    lineage_included: true,
    app_name: "Internal Ops",
    revision: 7,
    published_at: "2026-11-14T12:00:00Z",
    bundle_scanned: true,
    first_recorded_at: "2026-11-13T12:00:00Z",
    projects: [
      {
        project_id: "proj-1",
        name: "Ops",
        role: "app",
        readable: true,
        types: [person()],
      },
      {
        project_id: "proj-2",
        name: null,
        role: "source",
        readable: false,
        types: [],
      },
    ],
    unmatched: [{ kind: "entity_type", name: "ghost_type" }],
    ...overrides,
  };
}

let root: Root;
let node: HTMLDivElement;

async function mount() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/proj-1/apps/app-1/data"]}>
        <Routes>
          <Route
            path="/projects/:projectId/apps/:workspaceId/data"
            element={<AppDataPage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchAppDirectSources.mockResolvedValue(
    report({ lineage_included: false }),
  );
  api.fetchAppTypeSources.mockResolvedValue(
    report({ lineage_included: false }),
  );
  api.fetchAppSourceHistory.mockResolvedValue(report());
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

it("lists each type the app reads with its source and alerts", async () => {
  const base = report();
  api.fetchAppDataUsage.mockResolvedValue(
    report({
      projects: [
        { ...base.projects[0], types: [person({ withheld_sources: 1 })] },
        base.projects[1],
      ],
    }),
  );
  await mount();
  expect(api.fetchAppDataUsage).toHaveBeenCalledWith(
    "app-1",
    expect.any(AbortSignal),
  );
  expect(node.querySelector("h1")?.textContent).toBe("Data Internal Ops reads");
  const row = node.querySelector("tbody tr");
  expect(row?.textContent).toContain("Person");
  expect(row?.textContent).toContain("Someone on the roster");
  expect(row?.textContent).toContain("1,234");
  expect(row?.textContent).toContain("Shows Team name");
  expect(row?.textContent).toContain("Players tab");
  expect(row?.textContent).toContain("Named in the app's code");
  expect(node.textContent).toContain("What this app shows");
  expect(row?.textContent).not.toContain("No specific fields");
  expect(api.fetchAppTypeSources).not.toHaveBeenCalled();
  expect(node.textContent).toContain("A source project you can't open");
  expect(node.textContent).toContain("ghost_type");
  expect(node.textContent).not.toContain("{");
});

it("loads a type on demand into the SDK source trail dialog", async () => {
  api.fetchAppDataUsage.mockResolvedValue(report());
  await mount();
  const toggle = node.querySelector<HTMLButtonElement>(
    "button[aria-haspopup=dialog]",
  );
  await act(async () => toggle?.click());
  expect(api.fetchAppTypeSources).toHaveBeenCalledWith(
    "app-1",
    "person",
    expect.any(AbortSignal),
  );
  expect(document.querySelector("[role=dialog]")).not.toBeNull();
  expect(document.body.textContent).toContain("Players tab");
  // A type with one source opens its chain at once.
  expect(api.fetchAppSourceHistory).toHaveBeenCalledWith(
    "app-1",
    "person",
    "mapping-1",
    expect.any(AbortSignal),
  );
  expect(document.body.textContent).toContain("Roster edits");
  expect(document.body.textContent).toContain("Starts in");
  expect(document.body.textContent).toContain("Then feeds the table");
  expect(document.body.textContent).toContain("Feeds Roster spreadsheet");
  expect(document.body.textContent).toContain(
    "Each row becomes a Person record",
  );
  expect(document.body.textContent).toContain("Shown in this app");
  expect(document.body.textContent).toContain("1 more sources are restricted.");
  expect(document.body.textContent).not.toContain(
    "Newer source data has not reached this table.",
  );
  await openSummary("Details");
  expect(document.body.textContent).toContain(
    "Newer source data has not reached this table.",
  );
  const link = (kind: string, id: string) =>
    document.querySelector(`a[href="${assetInfoPath(kind, "proj-1", id)}"]`);
  expect(link("datatable", "table-1")?.textContent).toBe("Players tab");
  expect(
    link("spreadsheet_workspace", "sheet-1")?.closest("li")?.textContent,
  ).toContain("Lodge sheet: people edit these rows");
  expect(link("spreadsheet_workspace", "sheet-1")?.textContent).toBe(
    "Roster edits",
  );
  expect(link("connector", "conn-1")?.textContent).toBe("Roster spreadsheet");
});

it("shows an empty state when the app reads nothing yet", async () => {
  api.fetchAppDataUsage.mockResolvedValue(
    report({
      projects: [
        {
          project_id: "proj-1",
          name: "Ops",
          role: "app",
          readable: true,
          types: [],
        },
      ],
      unmatched: [],
      first_recorded_at: null,
    }),
  );
  await mount();
  expect(node.textContent).toContain("No ontology reads found yet");
  expect(node.textContent).toContain("no visitor reads recorded yet");
  expect(node.querySelector("table")).toBeNull();
});

it("says when the published bundle could not be scanned", async () => {
  api.fetchAppDataUsage.mockResolvedValue(report({ bundle_scanned: false }));
  await mount();
  expect(node.textContent).toContain("bundle could not be scanned");
});

it("shows the server's refusal", async () => {
  api.fetchAppDataUsage.mockRejectedValue(
    new Error("Only project admins can see an app's data."),
  );
  await mount();
  expect(node.querySelector('[role="alert"]')?.textContent).toBe(
    "Only project admins can see an app's data.",
  );
});

it("keeps the type list usable while sources load, and retries a failed drilldown", async () => {
  api.fetchAppDataUsage.mockResolvedValue(report());
  api.fetchAppTypeSources.mockRejectedValueOnce(
    new Error("Source request failed"),
  );
  await mount();
  await act(async () =>
    node
      .querySelector<HTMLButtonElement>("button[aria-haspopup=dialog]")
      ?.click(),
  );
  expect(document.querySelector("[role=alert]")?.textContent).toContain(
    "Source request failed",
  );
  const retry = [...document.querySelectorAll("button")].find(
    (button) => button.textContent === "Retry",
  );
  await act(async () => retry?.click());
  expect(document.querySelector("[role=alert]")).toBeNull();
  expect(document.body.textContent).toContain("Players tab");
});

it("aborts a source request when the drilldown closes", async () => {
  api.fetchAppDataUsage.mockResolvedValue(report());
  api.fetchAppTypeSources.mockImplementation(() => new Promise(() => {}));
  await mount();
  await act(async () =>
    node
      .querySelector<HTMLButtonElement>("button[aria-haspopup=dialog]")
      ?.click(),
  );
  const signal = api.fetchAppTypeSources.mock.calls[0][2] as AbortSignal;
  expect(signal.aborted).toBe(false);
  expect(document.querySelector("[role=status]")?.textContent).toBe(
    "Loading sources…",
  );
  const close = document.querySelector<HTMLButtonElement>(
    '[role=dialog] button[aria-label="Close"]',
  );
  expect(close).not.toBeNull();
  await act(async () => close?.click());
  expect(signal.aborted).toBe(true);
  expect(document.querySelector("[role=dialog]")).toBeNull();
});

async function openSummary(text: string) {
  const summary = [...document.querySelectorAll("summary")].find((item) =>
    item.textContent?.includes(text),
  );
  expect(summary, `Missing disclosure ${text}`).toBeDefined();
  await act(async () => {
    summary?.click();
    await new Promise((resolve) => setTimeout(resolve, 10));
  });
}

it("keeps hundreds of named source records behind a counted disclosure", async () => {
  const base = report();
  const original = person().sources[0];
  const repeated = Array.from({ length: 200 }, (_, index) => ({
    kind: "file",
    id: `file-${index}`,
    name: "Roster.xlsx",
    detail: null,
    refreshed_at: null,
    depth: 2,
    feeds: ["table-1"],
    connector_type: null,
  }));
  api.fetchAppDataUsage.mockResolvedValue(base);
  api.fetchAppTypeSources.mockResolvedValue(
    report({
      projects: [
        {
          ...base.projects[0],
          types: [
            person({
              sources: [
                { ...original, origins: [] },
                {
                  ...original,
                  mapping_id: "mapping-2",
                  table: {
                    ...original.table!,
                    id: "table-2",
                    name: "Second table",
                  },
                  origins: [],
                },
              ],
            }),
          ],
        },
      ],
    }),
  );
  api.fetchAppSourceHistory.mockResolvedValue(
    report({
      projects: [
        {
          ...base.projects[0],
          types: [person({ sources: [{ ...original, origins: repeated }] })],
        },
      ],
    }),
  );
  await mount();
  await act(async () =>
    node
      .querySelector<HTMLButtonElement>("button[aria-haspopup=dialog]")
      ?.click(),
  );
  expect(document.body.textContent).toContain("Second table");
  expect(api.fetchAppSourceHistory).not.toHaveBeenCalled();
  await openSummary("Players tab");
  expect(document.body.textContent).toContain("Roster.xlsx · 200 items");
  expect(
    document.querySelector(
      `a[href="${assetInfoPath("file", "proj-1", "file-199")}"]`,
    ),
  ).toBeNull();
  await openSummary("Roster.xlsx · 200 items");
  for (let index = 0; index < 200; index++)
    expect(
      document.querySelector(
        `a[href="${assetInfoPath("file", "proj-1", `file-${index}`)}"]`,
      ),
    ).not.toBeNull();
});

it("explains a type no table loads, and names a link type's ends", async () => {
  const base = report();
  const link: AppDataType = person({
    kind: "relationship_type",
    name: "touchpoint_with",
    display_name: "Touchpoint with person",
    description: null,
    icon: null,
    color: null,
    record_count: null,
    link_from: {
      name: "touchpoint",
      display_name: "Touchpoint",
      icon: "message",
      color: null,
    },
    link_to: {
      name: "person",
      display_name: "Person",
      icon: "user",
      color: null,
    },
    properties: [],
    sources: [],
    alerts: [],
  });
  const alertRule = person({
    name: "alert_rule",
    display_name: "Alert rule",
    description: null,
    record_count: 3,
    sources: [],
    alerts: [],
  });
  const withTypes = report({
    projects: [{ ...base.projects[0], types: [alertRule, link] }],
  });
  api.fetchAppDataUsage.mockResolvedValue(withTypes);
  api.fetchAppDirectSources.mockResolvedValue(withTypes);
  api.fetchAppTypeSources.mockResolvedValue(withTypes);
  await mount();
  const rows = [...node.querySelectorAll("tbody tr")];
  expect(rows[0].textContent).toContain("Created in Lodge");
  expect(rows[1].textContent).toContain("Touchpoint");
  expect(rows[1].textContent).toContain("Links");
  expect(
    rows[1].querySelector('[aria-label="Connects Touchpoint to Person"]'),
  ).not.toBeNull();
  await act(async () =>
    rows[0].querySelector<HTMLButtonElement>("button")?.click(),
  );
  const dialog = document.querySelector("[role=dialog]");
  expect(dialog?.textContent).toContain("No connection or table loads these");
  expect(dialog?.textContent).toContain("3 records");
  expect(dialog?.textContent).toContain("Team name");
});

it("keeps rows usable when direct sources fail to load", async () => {
  api.fetchAppDataUsage.mockResolvedValue(report());
  api.fetchAppDirectSources.mockRejectedValue(new Error("boom"));
  await mount();
  expect(node.querySelector("tbody tr")?.textContent).toContain(
    "Open to see sources",
  );
});

/** Mounts the page with one person type whose sources are `sources`. */
async function mountWithSources(
  sources: Partial<AppDataSource>[],
  history: Partial<AppDataSource> = {},
) {
  const base = report();
  const [source] = person().sources;
  const typed = (overrides: Partial<AppDataSource>[]) =>
    report({
      projects: [
        {
          ...base.projects[0],
          types: [
            person({
              sources: overrides.map((override, index) => ({
                ...source,
                mapping_id: `map-${index}`,
                ...override,
              })),
              alerts: [],
            }),
          ],
        },
      ],
    });
  const withSources = typed(sources);
  api.fetchAppDataUsage.mockResolvedValue(withSources);
  api.fetchAppDirectSources.mockResolvedValue(withSources);
  api.fetchAppTypeSources.mockResolvedValue(withSources);
  api.fetchAppSourceHistory.mockResolvedValue(
    typed([{ ...sources[0], ...history }]),
  );
  await mount();
  const row = node.querySelector("tbody tr");
  await act(async () =>
    row?.querySelector<HTMLButtonElement>("button")?.click(),
  );
  return { row, dialog: document.querySelector("[role=dialog]") };
}

it("tells a table whose access is being re-checked from one the viewer can't open", async () => {
  const { row, dialog } = await mountWithSources([
    { table: null, table_access_updating: true },
    { table: null },
  ]);
  expect(row?.textContent).toContain(
    "A source table whose access is being re-checked",
  );
  expect(row?.textContent).toContain("Access updating");
  expect(row?.textContent).toContain("A source table you can't open");
  expect(dialog?.textContent).toContain("Lodge is re-checking who can see it");
});

it("never claims a held table has no earlier steps", async () => {
  const { dialog } = await mountWithSources(
    [{ table: null, table_access_updating: true }],
    { origins: [], withheld_origins: 0 },
  );
  expect(dialog?.textContent).toContain(
    "Earlier steps show once Lodge finishes re-checking",
  );
  expect(dialog?.textContent).not.toContain("Nothing earlier is recorded");
});

it("counts held earlier sources apart from restricted ones", async () => {
  const { dialog } = await mountWithSources([{}], {
    withheld_origins: 1,
    updating_origins: 2,
  });
  expect(dialog?.textContent).toContain(
    "2 more sources are hidden while Lodge re-checks who can see them",
  );
  expect(dialog?.textContent).toContain("1 more sources are restricted.");
});
