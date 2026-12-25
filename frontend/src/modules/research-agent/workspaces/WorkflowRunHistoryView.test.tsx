// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ManagedPipelineDefinition } from "@/modules/pipelines/api";
import {
  testRun,
  testStep,
} from "@/modules/pipelines/pipelineRunHistoryTestRuns";
import { WorkflowRunHistoryView } from "./WorkflowRunHistoryView";

vi.mock("@/modules/members/api", () => ({
  listMembers: vi.fn().mockResolvedValue({
    members: [
      { user_id: "user-mark", display_name: "Mark Millbrook", email: "m@x.test" },
    ],
  }),
}));
const listPipelineRunEvents = vi.hoisted(() => vi.fn());
const getManagedPipelineRun = vi.hoisted(() => vi.fn());
vi.mock("@/modules/pipelines/managedPipelineRunsApi", async (original) => ({
  ...(await original<object>()),
  listPipelineRunEvents,
  getManagedPipelineRun,
  listManagedPipelineRunWritebacks: vi.fn().mockResolvedValue([]),
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const definition = {
  id: "pipeline",
  project_id: "project",
  active_version: 4,
  triggers: [],
  nodes: [
    { node_key: "ingest", display_name: "Load game video", enabled: true },
    { node_key: "score", display_name: "Find possessions", enabled: true },
  ],
} as unknown as ManagedPipelineDefinition;

const failedRun = testRun({
  id: "failed-run-1",
  status: "failed",
  actor_id: "user-mark",
  definition_version: 3,
  terminal_error_summary: "possession model returned no frames",
  nodes: [
    testStep({
      node_key: "ingest",
      run_id: "failed-run-1",
      counts: { row_count: 90 },
      output_assets: [
        { asset_kind: "datatable", asset_id: "table-1", name: "zones" },
      ],
    }),
    testStep({
      node_key: "score",
      run_id: "failed-run-1",
      status: "failed",
      started_at: "2026-10-30T14:00:50Z",
      completed_at: "2026-10-30T14:01:40Z",
      error_samples: [{ message: "no frames", traceback: "Traceback: frames" }],
    }),
  ],
});
const repeat = { ...failedRun, id: "failed-run-2" };
const earlierRun = testRun({
  id: "earlier-run",
  definition_version: 4,
  nodes: [
    testStep({
      node_key: "ingest",
      run_id: "earlier-run",
      counts: { row_count: 120 },
    }),
  ],
});

let cleanup: (() => Promise<void>) | null = null;
beforeEach(() => {
  listPipelineRunEvents.mockReset();
  listPipelineRunEvents.mockResolvedValue([]);
  getManagedPipelineRun.mockReset();
});
afterEach(async () => {
  await cleanup?.();
  cleanup = null;
});

async function mount(
  props: Partial<Parameters<typeof WorkflowRunHistoryView>[0]> = {},
) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const onRerunFrom = vi.fn();
  const onShowOnCanvas = vi.fn();
  const render = (overrides: typeof props) =>
    act(async () =>
      root.render(
        <WorkflowRunHistoryView
          definition={definition}
          runs={[failedRun, repeat, earlierRun]}
          branchName={null}
          initialRunId={null}
          starting={false}
          onShowOnCanvas={onShowOnCanvas}
          onRerun={vi.fn().mockResolvedValue(null)}
          onRerunFrom={onRerunFrom}
          {...overrides}
        />,
      ),
    );
  await render(props);
  cleanup = async () => {
    await act(async () => root.unmount());
    host.remove();
  };
  return { host, onRerunFrom, onShowOnCanvas, rerender: render };
}

function button(host: HTMLElement, label: string): HTMLButtonElement {
  const found = [...host.querySelectorAll("button")].find(
    (item) =>
      item.getAttribute("aria-label") === label ||
      item.textContent?.includes(label),
  );
  if (!found) throw new Error(`No button "${label}"`);
  return found;
}

describe("pipeline History", () => {
  it("opens a linked run outside the loaded history page", async () => {
    getManagedPipelineRun.mockResolvedValue(
      testRun({ id: "old-run", status: "failed" }),
    );
    const { host } = await mount({ initialRunId: "old-run" });
    expect(getManagedPipelineRun).toHaveBeenCalledWith(
      "old-run",
      expect.any(AbortSignal),
    );
    expect(host.textContent).toContain("old-run");
    expect(host.querySelector('button[aria-label="Back to history"]')).not.toBeNull();
  });

  it("does not display a linked run belonging to another pipeline", async () => {
    getManagedPipelineRun.mockResolvedValue(
      testRun({ id: "old-run", definition_id: "other" }),
    );
    const { host } = await mount({ initialRunId: "old-run" });
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "Run not found",
    );
  });
  it("lists who ran each run, its version and its error, with repeats collapsed", async () => {
    const { host } = await mount();
    const text = host.textContent ?? "";
    expect(text).toContain("Run by Mark Millbrook");
    expect(text).toContain("v3 (now v4)");
    expect(text).toContain("possession model returned no frames");
    expect(text).toContain("+1 more run failed the same way");
    expect(
      host.querySelectorAll('button[aria-label^="Open run"]'),
    ).toHaveLength(2);

    await act(async () =>
      button(host, "+1 more run failed the same way").click(),
    );
    expect(
      host.querySelectorAll('button[aria-label^="Open run"]'),
    ).toHaveLength(3);
  });

  it("filters to failures", async () => {
    const { host } = await mount();
    const select = host.querySelector<HTMLSelectElement>(
      'select[aria-label="Filter runs by status"]',
    )!;
    await act(async () => {
      select.value = "succeeded";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(
      host.querySelectorAll('button[aria-label^="Open run"]'),
    ).toHaveLength(1);
    expect(host.textContent).toContain("1 of 3 runs");
  });

  it("opens a run's page with its steps, failure, comparison and actions", async () => {
    const { host, onRerunFrom, onShowOnCanvas } = await mount();
    onRerunFrom.mockResolvedValue(null);

    await act(async () => button(host, "Open run failed-r").click());
    const text = host.textContent ?? "";
    expect(text).toContain("Load game video");
    expect(text).toContain("Find possessions");
    expect(text).toContain("no frames");
    expect(text).not.toContain("Show traceback");
    expect(text).not.toContain("Traceback: frames");
    expect(text).toContain("90 rows");
    expect(text).toContain("-30");
    expect(text).toContain("Main");
    // The step activity and the run log share one read of the run's events.
    expect(listPipelineRunEvents).toHaveBeenCalledTimes(1);

    await act(async () => button(host, "Show this run on the canvas").click());
    expect(onShowOnCanvas).toHaveBeenCalledWith("failed-run-1");

    await act(async () =>
      button(host, "Run again from the failed step").click(),
    );
    expect(onRerunFrom).toHaveBeenCalledWith("score");
  });

  it("never offers to purge outputs from a past run's page", async () => {
    const { host } = await mount();
    await act(async () => button(host, "Open run failed-r").click());
    await act(async () => button(host, "Load game video").click());
    expect(host.textContent).toContain("Outputs");
    expect(host.textContent).not.toContain("Purge");
  });

  it("opens the started run's page after running again", async () => {
    const started = testRun({
      id: "new-run-0",
      status: "running",
      completed_at: null,
    });
    const { host, onRerunFrom, rerender } = await mount();
    onRerunFrom.mockResolvedValue(started);
    await act(async () => button(host, "Open run failed-r").click());
    // The workspace prepends the started run before the start call resolves.
    await rerender({ runs: [started, failedRun, repeat, earlierRun] });
    await act(async () =>
      button(host, "Run again from the failed step").click(),
    );
    expect(host.querySelector("[aria-label='Back to history']")).not.toBeNull();
    expect(host.textContent).toContain("new-run-");
    expect(host.textContent).not.toContain(
      "possession model returned no frames",
    );
  });

  it("goes back to the list", async () => {
    const { host } = await mount({ initialRunId: "earlier-run" });
    expect(host.textContent).toContain(
      "No earlier successful run to compare with",
    );
    await act(async () => button(host, "Back to history").click());
    expect(
      host.querySelectorAll('button[aria-label^="Open run"]').length,
    ).toBeGreaterThan(0);
  });
});
