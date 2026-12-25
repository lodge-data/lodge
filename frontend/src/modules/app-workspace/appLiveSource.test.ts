import { expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { createAssetReads } from "../../../../sdks/typescript/src/assets";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { dispatchAppApiRpc } from "./appApiProxyBridge";
import { isCacheableAppRead } from "./appRpcReadCache";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));

it("pins live source reads to the host project and never caches the result", async () => {
  const id = "00000000-0000-4000-8000-000000000001";
  const post = (path: string, query: Record<string, unknown>, body: unknown) =>
    dispatchAppApiRpc(
      "project-1",
      { method: "POST", path, query, body },
      new AbortController().signal,
    );
  const assets = createAssetReads(
    {
      post,
      get: vi.fn(),
      getBinary: vi.fn(),
      upload: vi.fn(),
      delete: vi.fn(),
      uploadPart: vi.fn(),
    },
    CURRENT_PROJECT,
  );
  vi.mocked(apiFetch).mockResolvedValue({ Stage: "New" });
  await expect(
    assets.getLiveSourceRow(id, "Contact ID", "A1"),
  ).resolves.toEqual({ Stage: "New" });
  expect(apiFetch).toHaveBeenCalledWith(
    `/tables/${id}/live-source-row?project_id=project-1`,
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ key_column: "Contact ID", key_value: "A1" }),
    }),
  );
  expect(
    isCacheableAppRead("api", {
      method: "POST",
      path: `/tables/${id}/live-source-row`,
    }),
  ).toBe(false);
});
