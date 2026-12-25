import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  apiFetch,
}));

import { startManagedPipelineTriggerRun } from "@/modules/pipelines/api";

import { WorkflowRunWithInputs } from "./WorkflowRunWithInputs";
import type { TriggerInputForm } from "./workflowTriggerInputs";

const FORM = {
  trigger: { id: "t1", trigger_key: "game uploaded", display_name: "Game uploaded" },
  schema: { type: "object", properties: { video_id: { type: "string" } }, required: [] },
  unsupportedRequired: [],
} as unknown as TriggerInputForm;

beforeEach(() => apiFetch.mockReset());

describe("WorkflowRunWithInputs", () => {
  it("shows the action only for pipelines with a trigger that takes inputs", () => {
    const withForm = renderToStaticMarkup(
      <WorkflowRunWithInputs definitionId="d1" projectId="p1" forms={[FORM]} onStarted={() => {}} />,
    );
    const without = renderToStaticMarkup(
      <WorkflowRunWithInputs definitionId="d1" projectId="p1" forms={[]} onStarted={() => {}} />,
    );

    expect(withForm).toContain('aria-label="Run with inputs"');
    expect(without).toBe("");
  });

  it("posts the inputs and idempotency key to the trigger's runs route", async () => {
    apiFetch.mockResolvedValue({ id: "run-1" });

    await startManagedPipelineTriggerRun("d1", "game uploaded", {
      payload: { video_id: "v1" },
      event_id: "form-1",
    });

    expect(apiFetch).toHaveBeenCalledWith(
      "/admin/pipelines/definitions/d1/triggers/game%20uploaded/runs",
      {
        method: "POST",
        body: JSON.stringify({ payload: { video_id: "v1" }, event_id: "form-1" }),
      },
    );
  });
});
