// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/response";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import type {
  TabularOntologyMapping,
  TabularOntologyRun,
} from "@/modules/tabular-ontology/api";
const api = vi.hoisted(() => ({
  list: vi.fn(),
  table: vi.fn(),
  start: vi.fn(),
  run: vi.fn(),
  cancel: vi.fn(),
  admin: true,
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { is_admin: api.admin } }),
}));
vi.mock("@/modules/tabular-ontology/api", async (original) => ({
  ...(await original<object>()),
  listTabularOntologyMappings: api.list,
  getTabularDataTable: api.table,
  materializeTabularOntologyMapping: api.start,
  getTabularMaterializationRun: api.run,
  cancelTabularMaterializationRun: api.cancel,
}));
import { DataTableExtractionReview } from "@/modules/ontology-studio/DataTableExtractionReview";
import { MappingStatusBanner } from "@/modules/tabular-ontology/MappingStatusBanner";
import { useTabularMappingContext } from "@/modules/tabular-ontology/useTabularMappingContext";
(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;
const host = document.createElement("div");
document.body.append(host);
const root = createRoot(host);
const table = { asset_id: "table-one", name: "Orders" } as CompletenessAsset;
const mapping = {
  id: "mapping-one",
  datatable_id: table.asset_id,
  project_id: "project-one",
  name: "Orders mapping",
  status: "active",
  version: 1,
} as TabularOntologyMapping;
const run = {
  id: "run-one",
  mapping_id: mapping.id,
  status: "queued",
  stage: "queued",
  rows_processed: 0,
  rows_total: 0,
  health: {},
  execution_options: {},
} as TabularOntologyRun;
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function render(children: ReactNode) {
  await act(async () => root.render(children));
}
async function click(name: string) {
  const button = [...host.querySelectorAll("button")].find(
    (node) => node.textContent === name,
  )!;
  expect(button).toBeTruthy();
  await act(async () => button.click());
}
const configure = vi.fn();
function Review() {
  return (
    <DataTableExtractionReview
      projectId="project-one"
      table={table}
      onBack={() => {}}
      onClose={() => {}}
      onConfigure={configure}
    />
  );
}
function Context({
  id = "table-one",
  changed = () => {},
  editing = false,
}: {
  id?: string;
  changed?: () => void;
  editing?: boolean;
}) {
  const context = useTabularMappingContext("project-one", id, editing, changed);
  return (
    <>
      <MappingStatusBanner
        mappingStatusUnknown={context.mappingStatusUnknown}
        loading={context.loading}
        error={context.mappingError}
        activeMappingCount={
          context.loadedMappings.filter((row) => row.status === "active").length
        }
        onRetry={() => void context.reloadMappings()}
      />
      <span data-table>{context.selectedTable?.id}</span>
      <span data-context-error>{context.contextError}</span>
    </>
  );
}
afterEach(async () => {
  await render(null);
  vi.resetAllMocks();
  api.admin = true;
});
describe("DataTable extraction", () => {
  it("runs an active mapping directly and keeps live progress and cancellation", async () => {
    api.list.mockResolvedValue([mapping]);
    api.start.mockResolvedValue(run);
    api.run.mockResolvedValue(run);
    api.cancel.mockResolvedValue({ ...run, status: "cancelled" });
    await render(<Review />);
    expect(host.querySelector("select")?.value).toBe(mapping.id);
    await click("Start extraction");
    expect(api.start).toHaveBeenCalledExactlyOnceWith(mapping.id);
    expect(host.textContent).toContain("Waiting for a worker");
    await click("Cancel");
    expect(api.cancel).toHaveBeenCalledExactlyOnceWith(run.id);
    expect(host.textContent).toContain("Cancelled");
  });
  it("requires an explicit choice among multiple active mappings and excludes archived mappings", async () => {
    api.list.mockResolvedValue([
      mapping,
      { ...mapping, id: "two" },
      { ...mapping, id: "archived", status: "archived" },
    ]);
    await render(<Review />);
    expect(host.querySelector("select")?.value).toBe("");
    expect(host.querySelectorAll("option")).toHaveLength(3);
    expect(
      [...host.querySelectorAll("button")].find(
        (node) => node.textContent === "Start extraction",
      )?.disabled,
    ).toBe(true);
  });
  it("shows loading and read failures without claiming no active mapping; retries", async () => {
    const pending = deferred<TabularOntologyMapping[]>();
    api.list
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce([mapping]);
    await render(<Review />);
    expect(host.textContent).toContain("Loading mappings");
    expect(host.textContent).not.toContain("needs an active mapping");
    await act(async () =>
      pending.reject(new Error("Mapping service unavailable")),
    );
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "Mapping service unavailable",
    );
    await click("Reload mappings");
    expect(host.querySelector("select")?.value).toBe(mapping.id);
  });
  it("offers configuration only after a confirmed empty active list", async () => {
    api.list.mockResolvedValue([{ ...mapping, status: "archived" }]);
    await render(<Review />);
    await click("Configure mapping");
    expect(configure).toHaveBeenCalledOnce();
    expect(api.start).not.toHaveBeenCalled();
  });
  it("blocks duplicate starts and reports enqueue failures without claiming a queued run", async () => {
    const pending = deferred<TabularOntologyRun>();
    api.list.mockResolvedValue([mapping]);
    api.start.mockReturnValue(pending.promise);
    await render(<Review />);
    const start = [...host.querySelectorAll("button")].find(
      (node) => node.textContent === "Start extraction",
    )!;
    await act(async () => {
      start.click();
      start.click();
    });
    expect(api.start).toHaveBeenCalledOnce();
    await act(async () => pending.reject(new Error("Mapping was deactivated")));
    expect(host.textContent).toContain("Mapping was deactivated");
    expect(
      host.querySelector('[data-testid="materialization-progress"]'),
    ).toBeNull();
  });
  it("does not offer administrative run controls to a project member", async () => {
    api.admin = false;
    api.list.mockResolvedValue([mapping]);
    await render(<Review />);
    expect(
      [...host.querySelectorAll("button")].find(
        (node) => node.textContent === "Start extraction",
      )?.disabled,
    ).toBe(true);
  });
});
describe("mapping context", () => {
  it("publishes scoped mappings before slow columns, avoids project scans and ignores callback refreshes", async () => {
    const metadata = deferred<never>();
    api.table.mockReturnValue(metadata.promise);
    api.list.mockResolvedValue([mapping]);
    await render(<Context />);
    expect(host.textContent).toContain("1 active mapping");
    expect(api.list.mock.calls[0].slice(0, 3)).toEqual([
      "project-one",
      "table-one",
      true,
    ]);
    await render(<Context changed={() => {}} />);
    expect(api.list).toHaveBeenCalledOnce();
    expect(api.table).toHaveBeenCalledOnce();
  });
  it("ignores stale mapping responses when switching tables", async () => {
    const old = deferred<TabularOntologyMapping[]>();
    api.list.mockReturnValueOnce(old.promise).mockResolvedValueOnce([]);
    api.table.mockResolvedValue({ id: "table-two", columns: [] });
    await render(<Context />);
    await render(<Context id="table-two" />);
    await act(async () => old.resolve([mapping]));
    expect(host.textContent).toContain("No active mapping");
    expect(host.textContent).not.toContain("1 active mapping");
  });
  it("ignores a stale mapping failure after switching tables", async () => {
    const old = deferred<TabularOntologyMapping[]>();
    api.list.mockReturnValueOnce(old.promise).mockResolvedValueOnce([]);
    api.table.mockResolvedValue({ id: "table-two", columns: [] });
    await render(<Context />);
    await render(<Context id="table-two" />);
    await act(async () => old.reject(new Error("Old table lookup failed")));
    expect(host.textContent).toContain("No active mapping");
    expect(host.textContent).not.toContain("Old table lookup failed");
  });
  it.each([403, 404, 500])(
    "does not misreport a %i mapping read failure as an empty mapping list",
    async (status) => {
      api.list.mockRejectedValue(
        new ApiRequestError({ message: "Read failed", status }),
      );
      api.table.mockResolvedValue({ id: table.asset_id, columns: [] });
      await render(<Context />);
      expect(host.textContent).not.toContain("No active mapping");
      expect(host.textContent).toContain(
        status === 500 ? "Read failed" : "not available for your role",
      );
    },
  );
  it("loads relationship candidates only when editing", async () => {
    api.list.mockResolvedValue([mapping]);
    api.table.mockResolvedValue({ id: table.asset_id, columns: [] });
    await render(<Context />);
    expect(api.list).toHaveBeenCalledOnce();
    await render(<Context editing />);
    expect(api.list).toHaveBeenCalledTimes(2);
    expect(api.list.mock.calls[1].slice(0, 3)).toEqual([
      "project-one",
      undefined,
      false,
    ]);
  });
});
