// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SurfaceActivityContext } from "@/components/ui/surface-activity";

const api = vi.hoisted(() => ({
  listManagedPipelineRuns: vi.fn(),
  RUN_TERMINAL_STATUSES: new Set(["succeeded", "failed", "cancelled"]),
}));
vi.mock("@/modules/pipelines/api", () => api);
import { useManagedPipelineRunPolling } from "./useManagedPipelineRunPolling";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const onRuns = vi.fn();
let visibility = "visible";
let root: ReturnType<typeof createRoot>;

function Poller({
  status = "running",
  enabled = true,
}: {
  status?: string;
  enabled?: boolean;
}) {
  useManagedPipelineRunPolling({
    definitionId: "pipeline",
    triggersEnabled: enabled,
    latestRunId: "run",
    latestRunStatus: status,
    onRuns,
  });
  return null;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(
    () => visibility as DocumentVisibilityState,
  );
  api.listManagedPipelineRuns.mockResolvedValue([]);
  root = createRoot(document.createElement("div"));
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.restoreAllMocks();
  vi.useRealTimers();
});

async function render(active: boolean, status = "running", enabled = true) {
  await act(async () => {
    root.render(
      <SurfaceActivityContext.Provider value={active}>
        <Poller status={status} enabled={enabled} />
      </SurfaceActivityContext.Provider>,
    );
  });
}

it("pauses an inactive pipeline and refreshes immediately when reopened", async () => {
  await render(true);
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await render(false);
  await act(async () => vi.advanceTimersByTimeAsync(20_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await render(true);
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(3);
});

it("refreshes a reopened draft once without starting periodic polling", async () => {
  await render(false, "succeeded", false);
  await act(async () => vi.advanceTimersByTimeAsync(20_000));
  expect(api.listManagedPipelineRuns).not.toHaveBeenCalled();
  await render(true, "succeeded", false);
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await act(async () => vi.advanceTimersByTimeAsync(20_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
});

it("does not admit a response after the pipeline becomes inactive", async () => {
  let resolve!: (runs: never[]) => void;
  api.listManagedPipelineRuns.mockReturnValueOnce(
    new Promise<never[]>((done) => {
      resolve = done;
    }),
  );
  await render(true);
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  await render(false);
  await act(async () => resolve([]));
  expect(onRuns).not.toHaveBeenCalled();
});

it("keeps running pipelines current in a background browser tab", async () => {
  visibility = "hidden";
  await render(true);
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await render(false);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
});

it("uses the idle cadence for enabled triggers and skips hidden-browser idle refreshes", async () => {
  await render(true, "succeeded");
  await act(async () => vi.advanceTimersByTimeAsync(9_999));
  expect(api.listManagedPipelineRuns).not.toHaveBeenCalled();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  visibility = "hidden";
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await render(true, "succeeded", false);
  visibility = "visible";
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
});

it("waits for an unfinished poll before requesting another refresh", async () => {
  let resolve!: (runs: never[]) => void;
  api.listManagedPipelineRuns.mockReturnValueOnce(
    new Promise<never[]>((done) => { resolve = done; }),
  );
  await render(true);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(1);
  await act(async () => resolve([]));
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(api.listManagedPipelineRuns).toHaveBeenCalledTimes(2);
});
