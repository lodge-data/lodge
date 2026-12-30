// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { DataBrowser } from "./DataBrowser";
import { WorkspacePageNavigation } from "@/modules/library-tabs/WorkspacePageNavigation";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
const access = vi.hoisted(() => ({ canAdd: true }));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({ has: () => access.canAdd }),
}));
vi.mock("./NewItemDialog", () => ({
  NewItemDialog: ({
    initialKind,
    onCreated,
  }: {
    initialKind: string;
    onCreated: () => void;
  }) => <button onClick={onCreated}>Adding {initialKind}</button>,
}));
vi.mock("./DataRecordInspector", () => ({ DataRecordInspector: () => null }));
vi.mock("./DataRecordList", () => ({
  DataRecordList: ({
    records,
    onOpen,
  }: {
    records: { id: string; name: string }[];
    onOpen: (record: { id: string; name: string }) => void;
  }) => (
    <>
      <output>{records.map((record) => record.name).join(",")}</output>
      <button onClick={() => onOpen(records[0])}>Open record</button>
    </>
  ),
}));
let root: Root;
let container: HTMLDivElement;
let generation: number;
const render = async (refreshToken = 0, initialType = "") => {
  await act(async () =>
    root.render(
      <MemoryRouter>
        <DataBrowser
          projectId="project"
          refreshToken={refreshToken}
          initialType={initialType}
        />
      </MemoryRouter>,
    ),
  );
  await act(async () => vi.runOnlyPendingTimersAsync());
};
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  vi.clearAllMocks();
  generation = 1;
  access.canAdd = true;
  container = document.createElement("div");
  root = createRoot(container);
  vi.mocked(apiFetch).mockImplementation(async (path) => {
    if (path.startsWith("/ontology/"))
      return {
        entity_types: [{ name: `type_${generation}`, count: generation }],
        filterable_properties: [],
        filter_format: "",
      } as never;
    return {
      assets: [{ id: String(generation), name: `Record ${generation}` }],
      offset: 0,
      limit: 100,
    } as never;
  });
});

it("applies a changed type deep link to the current record browser", async () => {
  await render(0, "type_1");
  await render(0, "type_2");
  const paths = vi
    .mocked(apiFetch)
    .mock.calls.filter(([path]) => path.startsWith("/projects/"))
    .map(([path]) =>
      new URLSearchParams(path.split("?")[1]).get("entity_type"),
    );
  expect(paths).toEqual(["type_1", "type_2"]);
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
});

it("refreshes record rows and the complete type rail together", async () => {
  await render();
  expect(container.textContent).toContain("Type 1");
  expect(container.textContent).toContain("Record 1");
  generation = 2;
  await act(async () =>
    container
      .querySelector<HTMLButtonElement>('[aria-label="Refresh items"]')!
      .click(),
  );
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(container.textContent).toContain("Type 2");
  expect(container.textContent).toContain("Record 2");
  expect(container.textContent).not.toContain("Type 1");
  generation = 3;
  await render(1);
  expect(container.textContent).toContain("Type 3");
  expect(container.textContent).toContain("Record 3");
  const facets = vi
    .mocked(apiFetch)
    .mock.calls.filter(([path]) => path.startsWith("/ontology/"));
  const rows = vi
    .mocked(apiFetch)
    .mock.calls.filter(([path]) => path.startsWith("/projects/"));
  expect(facets).toHaveLength(3);
  expect(rows).toHaveLength(3);
  expect(
    facets.every(
      ([path]) =>
        path.includes("include_all=true") &&
        path.includes("include_type_counts=false") &&
        path.includes("include_properties=false"),
    ),
  ).toBe(true);
});

it("shows type options when totals were not requested", async () => {
  vi.mocked(apiFetch).mockImplementation(
    async (path) =>
      (path.startsWith("/ontology/")
        ? {
            entity_types: [
              { name: "person", display_name: "People", count: null },
            ],
            filterable_properties: [],
            filter_format: "",
          }
        : { assets: [], limit: 100, offset: 0 }) as never,
  );
  await render();
  expect(
    container.querySelector('nav[aria-label="Kinds"]')?.textContent,
  ).toContain("People");
  expect(container.textContent).not.toContain("NaN");
});

it("opens records through the surrounding tabset and omits the Studio launcher inside Studio", async () => {
  const openPage = vi.fn();
  await act(async () =>
    root.render(
      <MemoryRouter>
        <WorkspacePageNavigation.Provider value={openPage}>
          <DataBrowser projectId="project" onDefinition={vi.fn()} />
        </WorkspacePageNavigation.Provider>
      </MemoryRouter>,
    ),
  );
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(
    container.querySelector('[aria-label="Open Ontology Studio"]'),
  ).toBeNull();
  expect(container.querySelector("h1")).toBeNull();
  await act(async () =>
    [...container.querySelectorAll("button")]
      .find((button) => button.textContent === "Open record")!
      .click(),
  );
  expect(openPage).toHaveBeenCalledWith("/projects/project/entities/1");
});

const buttonNamed = (text: string) =>
  [...container.querySelectorAll("button")].find(
    (button) => button.textContent === text,
  );

it("adds an item of the open kind and shows it in the list", async () => {
  await render(0, "type_1");
  await act(async () => buttonNamed("New item")!.click());
  generation = 2;
  await act(async () => buttonNamed("Adding type_1")!.click());
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(container.textContent).toContain("Record 2");
});

it("does not offer New item to people who cannot change data", async () => {
  access.canAdd = false;
  await render();
  expect(buttonNamed("New item")).toBeUndefined();
});
