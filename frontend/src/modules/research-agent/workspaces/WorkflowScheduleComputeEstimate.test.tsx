// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PipelineScheduleComputeEstimate } from "@/modules/pipelines/pipelineScheduleComputeEstimateApi";

import { WorkflowScheduleComputeEstimate } from "./WorkflowScheduleComputeEstimate";

const mocks = vi.hoisted(() => ({ estimate: vi.fn() }));

vi.mock("@/modules/pipelines/pipelineScheduleComputeEstimateApi", () => ({
  getPipelineScheduleComputeEstimate: mocks.estimate,
}));

const measured: PipelineScheduleComputeEstimate = {
  status: "estimated",
  runs_measured: 3,
  vcpu_hours_per_run: 0.5,
  scheduled_runs_per_month: 30.4,
  monthly_vcpu_hours: 15.2,
  usd_per_vcpu_hour: null,
  monthly_usd: null,
};

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
});

async function render(updatedAt = "2026-11-09T10:00:00Z") {
  await act(async () =>
    root.render(
      <WorkflowScheduleComputeEstimate definitionId="def-1" definitionUpdatedAt={updatedAt} />,
    ),
  );
}

describe("WorkflowScheduleComputeEstimate", () => {
  it("shows the monthly cost when compute is billed", async () => {
    mocks.estimate.mockResolvedValue({ ...measured, usd_per_vcpu_hour: 0.3, monthly_usd: 4.56 });
    await render();
    expect(mocks.estimate).toHaveBeenCalledWith("def-1");
    expect(host.textContent).toBe("About $4.56 a month");
  });

  it("shows vCPU-hours when compute is not billed", async () => {
    mocks.estimate.mockResolvedValue(measured);
    await render();
    expect(host.textContent).toBe("About 15.2 vCPU-hours a month");
  });

  it("asks for a first run before it can estimate", async () => {
    mocks.estimate.mockResolvedValue({
      ...measured,
      status: "not_run_yet",
      runs_measured: 0,
      vcpu_hours_per_run: null,
      monthly_vcpu_hours: null,
    });
    await render();
    expect(host.textContent).toBe("Estimate after the first run");
  });

  it("waits for the next run when recent runs have no metered compute", async () => {
    mocks.estimate.mockResolvedValue({
      ...measured,
      status: "not_measured",
      vcpu_hours_per_run: null,
      monthly_vcpu_hours: null,
    });
    await render();
    expect(host.textContent).toBe("Estimate after the next run");
  });

  it("is hidden for a pipeline with no schedule", async () => {
    mocks.estimate.mockResolvedValue({
      ...measured,
      status: "no_schedule",
      scheduled_runs_per_month: 0,
    });
    await render();
    expect(host.textContent).toBe("");
  });

  it("says the estimate is unavailable when it cannot load", async () => {
    mocks.estimate.mockRejectedValue(new Error("Pipeline not found"));
    await render();
    expect(host.textContent).toBe("Estimate unavailable");
  });

  it("refetches after the pipeline is edited and keeps the last estimate meanwhile", async () => {
    mocks.estimate.mockResolvedValueOnce(measured);
    await render("2026-11-09T10:00:00Z");
    mocks.estimate.mockReturnValueOnce(new Promise(() => {}));
    await render("2026-11-09T11:00:00Z");
    expect(mocks.estimate).toHaveBeenCalledTimes(2);
    expect(host.textContent).toBe("About 15.2 vCPU-hours a month");
  });

  it("never shows another pipeline's estimate while the new one loads", async () => {
    mocks.estimate.mockResolvedValueOnce(measured);
    await render();
    mocks.estimate.mockReturnValueOnce(new Promise(() => {}));
    await act(async () =>
      root.render(
        <WorkflowScheduleComputeEstimate
          definitionId="def-2"
          definitionUpdatedAt="2026-11-09T10:00:00Z"
        />,
      ),
    );
    expect(mocks.estimate).toHaveBeenLastCalledWith("def-2");
    expect(host.textContent).toBe("");
  });
});
