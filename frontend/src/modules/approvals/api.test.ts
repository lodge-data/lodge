import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetchMock = vi.fn();
vi.mock("@/api/client", () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

import { handleResponse } from "@/api/response";
import {
  bulkReviewOperationRuns,
  executeOperationRun,
  fetchEmailSendPreview,
  getPendingApprovalCount,
  listRunOperationRuns,
} from "./api";

describe("listRunOperationRuns", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue([]);
  });

  it("keys the run-scoped listing by the propose run-node id", async () => {
    await listRunOperationRuns("proj-1", { runNodeId: "node-9" });
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/for-pipeline-run?project_id=proj-1&managed_pipeline_run_node_id=node-9",
    );
  });

  it("keys by the pipeline run id when given one", async () => {
    await listRunOperationRuns("proj-1", { runId: "run-7" });
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/for-pipeline-run?project_id=proj-1&managed_pipeline_run_id=run-7",
    );
  });

  it("sends both keys when both are supplied", async () => {
    await listRunOperationRuns("proj-1", {
      runId: "run-7",
      runNodeId: "node-9",
    });
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/for-pipeline-run?project_id=proj-1&managed_pipeline_run_id=run-7&managed_pipeline_run_node_id=node-9",
    );
  });
});

describe("executeOperationRun", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({ id: "run-1", status: "succeeded" });
  });

  it("POSTs to the shared by-id execute endpoint", async () => {
    await executeOperationRun("run-1");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/run-1/execute",
      { method: "POST" },
    );
  });
});

describe("bulkReviewOperationRuns", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({
      action: "approve_execute",
      total: 2,
      succeeded: 2,
      failed: 0,
      results: [],
    });
  });

  it("POSTs the selected runs to the bulk review endpoint", async () => {
    await bulkReviewOperationRuns(
      "proj-1",
      ["run-1", "run-2"],
      "approve_execute",
      { "run-2": "v-2" },
    );
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/bulk-review",
      {
        method: "POST",
        body: JSON.stringify({
          project_id: "proj-1",
          run_ids: ["run-1", "run-2"],
          action: "approve_execute",
          expected_versions: { "run-2": "v-2" },
        }),
      },
    );
  });
});

describe("getPendingApprovalCount", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({ count: 4 });
  });

  it("GETs the cheap pending-count endpoint scoped to the project", async () => {
    const signal = new AbortController().signal;
    const count = await getPendingApprovalCount("proj-1", { signal });
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/pending-count?project_id=proj-1",
      { signal },
    );
    expect(count).toBe(4);
  });
});

describe("fetchEmailSendPreview", () => {
  beforeEach(() => apiFetchMock.mockReset());

  it("is null, not an error, when the run's operation sends no email", async () => {
    apiFetchMock.mockImplementation(() =>
      handleResponse(new Response(null, { status: 204 })),
    );
    await expect(fetchEmailSendPreview("run-1")).resolves.toBeNull();
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs/run-1/email-preview",
    );
  });

  it("returns the preview for an email operation", async () => {
    const preview = {
      provider: "smtp",
      from_address: "office@example.com",
      to: ["a@example.com"],
      subject: "Hello",
      body: "Body",
      recipient_error: null,
    };
    apiFetchMock.mockImplementation(() =>
      handleResponse(
        new Response(JSON.stringify(preview), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    await expect(fetchEmailSendPreview("run-2")).resolves.toEqual(preview);
  });
});
