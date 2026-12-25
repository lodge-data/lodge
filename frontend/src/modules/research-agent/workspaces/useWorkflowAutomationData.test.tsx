// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SurfaceActivityContext } from "@/components/ui/surface-activity";
import { ApiRequestError, setApiFetchTransport } from "@/api/client";
import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";
import {
  getManagedPipelineRun as readRun,
  listManagedPipelineRuns as readRuns,
} from "@/modules/pipelines/managedPipelineRunsApi";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/api";

const api = vi.hoisted(() => ({
  getManagedPipelineDefinition: vi.fn(),
  getManagedPipelineGraph: vi.fn(),
  getManagedPipelineRun: vi.fn(),
  listAdminConnectors: vi.fn(),
  listFunctionsForDefinition: vi.fn(),
  listManagedPipelineNodeTypes: vi.fn(),
  listManagedPipelineRuns: vi.fn(),
}));
vi.mock("@/modules/pipelines/api", () => api);
vi.mock("../conversationAssetsApi", () => ({
  listConversationAssets: vi.fn(async () => []),
}));
vi.mock("@/modules/transforms/api", () => ({
  fetchProjectTransforms: vi.fn(async () => []),
}));
import {
  useWorkflowAutomationData,
  useWorkflowRunDetails,
} from "./useWorkflowAutomationData";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const definition = (id: string) =>
  ({
    id,
    project_id: "p",
    name: id,
    active_version: 1,
    triggers_enabled: true,
    nodes: [],
    triggers: [],
  }) as unknown as ManagedPipelineDefinition;
const status = {
  id: "run",
  definition_id: "pipeline",
  updated_at: "2026-10-25T12:00:00Z",
  status: "pending",
  details_loaded: false,
  input_fingerprints: {},
  output_assets: [],
  aggregate_counts: {},
  terminal_error_summary: null,
  nodes: [],
} as unknown as ManagedPipelineRunRead;
const full = {
  ...status,
  details_loaded: true,
  aggregate_counts: { row_count: 7 },
};
let data: ReturnType<typeof useWorkflowAutomationData>;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
function Harness({
  id = "pipeline",
  snapshot = () => {},
  history = false,
}: {
  id?: string;
  snapshot?: (value: Record<string, unknown>) => void;
  history?: boolean;
}) {
  const loaded = useWorkflowAutomationData({
    definitionId: id,
    environmentId: null,
    pushSnapshot: snapshot,
  });
  data = loaded;
  const load = loaded.load;
  useEffect(() => {
    void load();
  }, [load]);
  const details = useWorkflowRunDetails({
    definitionId: id,
    environmentId: null,
    runId: data.runs[0]?.id ?? null,
    includeHistory: history,
    refresh: data.runRefresh,
    setRuns: data.setRuns,
  });
  return (
    <output>
      {JSON.stringify({
        name: data.definition?.name,
        loading: data.loading,
        details: data.runs[0]?.details_loaded,
        counts: data.runs[0]?.aggregate_counts,
        runStatus: data.runs[0]?.status,
        error: data.error ?? details.error,
        detailLoading: details.loading,
      })}
    </output>
  );
}
beforeEach(() => {
  vi.clearAllMocks();
  api.getManagedPipelineDefinition.mockImplementation(async (id: string) =>
    definition(id),
  );
  api.getManagedPipelineGraph.mockResolvedValue({ nodes: [] });
  for (const mock of [
    api.listAdminConnectors,
    api.listFunctionsForDefinition,
    api.listManagedPipelineNodeTypes,
  ])
    mock.mockResolvedValue([]);
  api.listManagedPipelineRuns.mockResolvedValue([status]);
  api.getManagedPipelineRun.mockResolvedValue(full);
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  setApiFetchTransport(null);
  setViewAs(null);
});
const state = () => JSON.parse(host.textContent!);

it("paints the pipeline and active-run status before any historical content is admitted", async () => {
  const details = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValue(details.promise);
  await act(async () => root.render(<Harness />));
  expect(state()).toMatchObject({
    name: "pipeline",
    loading: false,
    details: false,
    counts: {},
  });
  expect(api.listManagedPipelineRuns).toHaveBeenCalledWith({
    definitionId: "pipeline",
    limit: 50,
    includeDetails: false,
  });
  expect(api.getManagedPipelineRun).toHaveBeenCalledTimes(1);
  await act(async () => {
    details.resolve(full);
  });
  expect(state()).toMatchObject({ details: true, counts: { row_count: 7 } });
});

it("does not reload when persisting the tab replaces its snapshot callback", async () => {
  await act(async () => root.render(<Harness snapshot={() => {}} />));
  await act(async () => root.render(<Harness snapshot={() => {}} />));
  expect(api.getManagedPipelineDefinition).toHaveBeenCalledTimes(1);
});

it("drops a stale definition response after switching pipelines", async () => {
  const first = deferred<ManagedPipelineDefinition>();
  api.getManagedPipelineDefinition.mockImplementation((id: string) =>
    id === "first" ? first.promise : Promise.resolve(definition(id)),
  );
  await act(async () => root.render(<Harness id="first" />));
  await act(async () => root.render(<Harness id="second" />));
  expect(state().name).toBe("second");
  await act(async () => first.resolve(definition("first")));
  expect(state().name).toBe("second");
});

it("does not overlap detail reads and clears saved content when renewed access fails", async () => {
  const details = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValueOnce(details.promise);
  await act(async () => root.render(<Harness />));
  await act(async () => data.acceptRuns([status]));
  expect(api.getManagedPipelineRun).toHaveBeenCalledTimes(1);
  await act(async () => details.resolve(full));
  expect(state().counts).toEqual({ row_count: 7 });
  api.getManagedPipelineRun.mockRejectedValueOnce(
    new Error("Permission denied"),
  );
  await act(async () => data.acceptRuns([status]));
  expect(state()).toMatchObject({
    counts: {},
    details: false,
    error: "Permission denied",
  });
  await act(async () => data.acceptRuns([status]));
  expect(state()).toMatchObject({ details: true, error: null });
});


it("keeps the selected step's details visible while a newer revision loads", async () => {
  const node = { id: "node", node_key: "sync", updated_at: status.updated_at, status: "running",
    counts: { processed_files: 10 }, output_assets: [], input_fingerprints: {},
    error_samples: [], skipped_reason: null };
  const initial = { ...full, nodes: [node] } as unknown as ManagedPipelineRunRead;
  api.listManagedPipelineRuns.mockResolvedValue([{ ...status, nodes: [node] }]);
  api.getManagedPipelineRun.mockResolvedValueOnce(initial);
  await act(async () => root.render(<Harness />));
  const next = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValueOnce(next.promise);
  const newerNode = { ...node, updated_at: "2026-10-25T12:01:00Z", counts: {} };
  const newer = { ...status, updated_at: newerNode.updated_at, nodes: [newerNode] } as unknown as ManagedPipelineRunRead;
  await act(async () => data.acceptRuns([newer]));
  expect(data.runs[0].nodes[0].counts).toEqual({ processed_files: 10 });
  expect(data.runs[0].nodes[0].updated_at).toBe(newerNode.updated_at);
  await act(async () => next.resolve({ ...newer, details_loaded: true, nodes: [{ ...newerNode, counts: { processed_files: 20 } }] } as unknown as ManagedPipelineRunRead));
  expect(data.runs[0].nodes[0].counts).toEqual({ processed_files: 20 });
});

it("removes withheld content even if the run revision did not change", async () => {
  const node = { id: "node", node_key: "sync", updated_at: status.updated_at, status: "running",
    counts: { processed_files: 10 }, output_assets: [], input_fingerprints: {},
    error_samples: [{ message: "private" }], skipped_reason: null };
  const initial = { ...full, nodes: [node] } as unknown as ManagedPipelineRunRead;
  api.listManagedPipelineRuns.mockResolvedValue([{ ...status, nodes: [node] }]);
  api.getManagedPipelineRun.mockResolvedValueOnce(initial);
  await act(async () => root.render(<Harness />));
  const pending = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValueOnce(pending.promise);
  const withheld = { ...status, nodes: [{ ...node, counts: {}, error_samples: [],
    content_withheld_reason: "inputs_not_verified" }] } as unknown as ManagedPipelineRunRead;
  await act(async () => data.acceptRuns([withheld]));
  expect(data.runs[0].nodes[0].error_samples).toEqual([]);
  await act(async () => pending.resolve(initial));
  expect(data.runs[0].nodes[0].error_samples).toEqual([]);
  api.getManagedPipelineRun.mockResolvedValueOnce(initial);
  await act(async () => data.acceptRuns([{ ...status, nodes: [node] } as unknown as ManagedPipelineRunRead]));
  expect(data.runs[0].nodes[0].error_samples).toEqual([{ message: "private" }]);
});

it("opens full historical reports only when the test-results view asks for them", async () => {
  api.listManagedPipelineRuns.mockImplementation(
    async (params: { includeDetails?: boolean }) =>
      params.includeDetails === false ? [status] : [full],
  );
  await act(async () => root.render(<Harness history />));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledWith({
    definitionId: "pipeline",
    limit: 50,
  }, expect.any(AbortSignal));
  expect(state()).toMatchObject({
    counts: { row_count: 7 },
    detailLoading: false,
  });
});

it("does not rewind a newer run status when an older saved-results response arrives", async () => {
  const delayed = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValueOnce(delayed.promise);
  await act(async () => root.render(<Harness />));
  const newer = {
    ...status,
    status: "succeeded",
    updated_at: "2026-10-25T23:00:00Z",
  };
  await act(async () => data.acceptRuns([newer]));
  await act(async () => delayed.resolve(full));
  expect(state()).toMatchObject({ runStatus: "succeeded", details: false });
  api.getManagedPipelineRun.mockResolvedValueOnce({
    ...newer,
    details_loaded: true,
  });
  await act(async () => data.acceptRuns([newer]));
  expect(state()).toMatchObject({ runStatus: "succeeded", details: true });
});

it.each([false, true])("clears inactive run details and rechecks access on return (history: %s)", async (history) => {
  api.listManagedPipelineRuns.mockImplementation(
    async (params: { includeDetails?: boolean }) =>
      params.includeDetails === false ? [status] : [full],
  );
  const render = (active: boolean) => root.render(
    <SurfaceActivityContext.Provider value={active}>
      <Harness history={history} />
    </SurfaceActivityContext.Provider>,
  );
  await act(async () => render(true));
  expect(state()).toMatchObject({ details: true, counts: { row_count: 7 } });
  await act(async () => render(false));
  expect(state()).toMatchObject({ details: false, counts: {} });
  const pending = deferred<ManagedPipelineRunRead>();
  const pendingHistory = deferred<ManagedPipelineRunRead[]>();
  if (history) api.listManagedPipelineRuns.mockReturnValueOnce(pendingHistory.promise);
  else api.getManagedPipelineRun.mockReturnValueOnce(pending.promise);
  await act(async () => render(true));
  expect(state()).toMatchObject({ details: false, counts: {} });
  await act(async () => {
    if (history) pendingHistory.reject(new Error("Permission denied"));
    else pending.reject(new Error("Permission denied"));
  });
  expect(state()).toMatchObject({ details: false, error: "Permission denied" });
});

it("does not restore details from a request that finishes after leaving the pipeline", async () => {
  const details = deferred<ManagedPipelineRunRead>();
  api.getManagedPipelineRun.mockReturnValueOnce(details.promise);
  const render = (active: boolean) => root.render(
    <SurfaceActivityContext.Provider value={active}>
      <Harness />
    </SurfaceActivityContext.Provider>,
  );
  await act(async () => render(true));
  await act(async () => render(false));
  await act(async () => details.resolve(full));
  expect(state()).toMatchObject({ details: false, counts: {} });
});

it.each([false, true])("starts a fresh access check after rapid tab switching (history: %s)", async (history) => {
  const oldResponse = deferred<Response>();
  const signals: (AbortSignal | null | undefined)[] = [];
  setApiFetchTransport(async (_path, init) => {
    signals.push(init.signal);
    return signals.length === 1
      ? oldResponse.promise
      : Response.json({ detail: "Permission denied" }, { status: 403 });
  });
  api.getManagedPipelineRun.mockImplementation(readRun);
  api.listManagedPipelineRuns.mockImplementation(
    (params, signal) => params.includeDetails === false ? Promise.resolve([status]) : readRuns(params, signal),
  );
  const render = (active: boolean) => root.render(
    <SurfaceActivityContext.Provider value={active}>
      <Harness history={history} />
    </SurfaceActivityContext.Provider>,
  );
  await act(async () => render(true));
  expect(signals).toHaveLength(1);
  await act(async () => render(false));
  await act(async () => render(true));
  expect(signals).toHaveLength(2);
  expect(signals[0]?.aborted).toBe(true);
  expect(state()).toMatchObject({ details: false, counts: {}, error: "Permission denied" });
  await act(async () => oldResponse.resolve(Response.json(history ? [full] : full)));
  expect(state()).toMatchObject({ details: false, counts: {}, error: "Permission denied" });
});

const refused = (message: string) =>
  new ApiRequestError({ status: 403, message: message as never });

it("opens the pipeline without function source or connectors the reader cannot see", async () => {
  api.listFunctionsForDefinition.mockRejectedValue(
    refused("This action requires the tenant.ontology.manage capability"),
  );
  api.listAdminConnectors.mockRejectedValue(
    refused("This action requires the tenant.connector.manage capability"),
  );
  await act(async () => root.render(<Harness />));
  expect(state()).toMatchObject({ name: "pipeline", error: null });
});

it("still fails the load when function source fails for another reason", async () => {
  api.listFunctionsForDefinition.mockRejectedValue(
    new ApiRequestError({ status: 500, message: "Server error" as never }),
  );
  await act(async () => root.render(<Harness />));
  expect(state()).not.toHaveProperty("name");
  expect(state().error).toBe("Server error");
});

it("names the viewed person, not a capability, when they cannot open the pipeline", async () => {
  viewAsSomeone();
  api.getManagedPipelineDefinition.mockRejectedValue(
    refused("This action requires the tenant.pipeline.manage capability"),
  );
  await act(async () => root.render(<Harness />));
  expect(state().error).toBe("Avery Auditor cannot open this pipeline.");
});
