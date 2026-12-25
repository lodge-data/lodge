import { beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { createPipelineRuns } from "../../../../sdks/typescript/src/pipelines";
import { createAssetReads } from "../../../../sdks/typescript/src/assets";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { dispatchAppApiRpc } from "./appApiProxyBridge";
import { isCacheableAppRead } from "./appRpcReadCache";
vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));
const mock = vi.mocked(apiFetch);
const ID = "00000000-0000-4000-8000-000000000001";
const signal = new AbortController().signal;
const transport = {
  get: (path: string, query: Record<string, unknown>) =>
    dispatchAppApiRpc(
      "workspace-project",
      { method: "GET", path, query },
      signal,
    ),
  post: (
    path: string,
    query: Record<string, unknown>,
    body: unknown,
    opts?: { folderId?: string },
  ) =>
    dispatchAppApiRpc(
      "workspace-project",
      { method: "POST", path, query, body, ...opts },
      signal,
    ),
};
const pipelines = createPipelineRuns(transport, CURRENT_PROJECT);
beforeEach(() => mock.mockReset());
it("pins every approved pipeline request to the host project", async () => {
  mock.mockResolvedValue({ id: ID });
  await pipelines.listPipelineTriggers();
  await pipelines.startPipelineRun(
    ID,
    "submit",
    { reference: "sample" },
    { eventId: "stable" },
  );
  await pipelines.getPipelineRun(ID);
  await pipelines.cancelPipelineRun(ID);
  expect(mock.mock.calls.map((call) => call[0])).toEqual([
    "/projects/workspace-project/pipeline-triggers?project_id=workspace-project",
    `/projects/workspace-project/pipeline-triggers/${ID}/submit/runs?project_id=workspace-project`,
    `/projects/workspace-project/pipeline-runs/${ID}?project_id=workspace-project`,
    `/projects/workspace-project/pipeline-runs/${ID}/cancel?project_id=workspace-project`,
  ]);
  expect(JSON.parse(String(mock.mock.calls[1][1]?.body))).toEqual({
    payload: { reference: "sample" },
    event_id: "stable",
  });
});
it("does not admit another project's pipeline or admin authoring", async () => {
  for (const path of [
    `/projects/another/pipeline-triggers/${ID}/submit/runs`,
    `/admin/pipelines/definitions/${ID}/runs`,
  ])
    await expect(
      dispatchAppApiRpc(
        "workspace-project",
        { method: "POST", path, body: {} },
        signal,
      ),
    ).rejects.toThrow(/not available/);
  expect(mock).not.toHaveBeenCalled();
});
it("does not cache evolving run status", () => {
  expect(
    isCacheableAppRead("api", {
      method: "GET",
      path: `/projects/${CURRENT_PROJECT}/pipeline-runs/${ID}`,
    }),
  ).toBe(false);
});
it("preserves the authorized folder during video registration", async () => {
  mock.mockResolvedValue({ target_kind: "video", assets: [] });
  const assets = createAssetReads(
    {
      ...transport,
      getBinary: vi.fn(),
      upload: vi.fn(),
      delete: vi.fn(),
      uploadPart: vi.fn(),
    },
    CURRENT_PROJECT,
  );
  await assets.promoteFile(ID, { folderId: ID });
  expect(mock.mock.calls[0][0]).toBe(
    `/projects/workspace-project/files/${ID}/promote?defer_processing=true&project_id=workspace-project`,
  );
  expect(mock.mock.calls[0][1]?.headers).toHaveProperty(
    "X-Lodge-Library-Folder",
    ID,
  );
});
