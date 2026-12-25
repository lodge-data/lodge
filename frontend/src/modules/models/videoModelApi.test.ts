import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, uploadProjectFile } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  uploadProjectFile: vi.fn(),
}));

vi.mock("@/api/client", () => {
  class ApiRequestError extends Error {
    status: number;
    rawDetail?: unknown;
    constructor(init: {
      status: number;
      message: unknown;
      rawDetail?: unknown;
    }) {
      super(typeof init.message === "string" ? init.message : "localized");
      this.status = init.status;
      this.rawDetail = init.rawDetail;
    }
  }
  return { ApiRequestError, apiFetch };
});
vi.mock("@/modules/workspace/fileUploadRouting", () => ({ uploadProjectFile }));

import { type BundleProgress, uploadBundleVersion } from "./videoModelApi";

const finished = {
  id: "j1",
  model_id: "m1",
  operation: "register_file",
  status: "succeeded",
  phase: "Complete",
  bytes_done: 30,
  bytes_total: 30,
  cancel_requested: false,
  error: null,
  model_version: { id: "v1", version: 1 },
  source_revision: null,
  created_at: "2026-11-15T00:00:00Z",
  completed_at: "2026-11-15T00:00:01Z",
};

beforeEach(() => {
  apiFetch.mockReset();
  uploadProjectFile.mockReset();
});

describe("uploadBundleVersion", () => {
  it("uploads the file, registers it as a job, and resolves with the version", async () => {
    uploadProjectFile.mockImplementation(
      async (
        _project: string,
        _file: File,
        onProgress: (sent: number) => void,
      ) => {
        onProgress(5);
        onProgress(10);
        return { id: "f1" };
      },
    );
    apiFetch.mockResolvedValue(finished);
    const seen: BundleProgress[] = [];

    const version = await uploadBundleVersion(
      "p1",
      "m1",
      new File(["0123456789"], "b.zip"),
      (progress) => seen.push(progress),
      "folder-1",
    );

    expect(uploadProjectFile).toHaveBeenCalledWith(
      "p1",
      expect.any(File),
      expect.any(Function),
      "folder-1",
    );
    expect(apiFetch).toHaveBeenCalledWith("/models/m1/versions/from-file", {
      method: "POST",
      body: JSON.stringify({ file_id: "f1" }),
    });
    expect(seen.slice(0, 2)).toEqual([
      { stage: "upload", percent: 50 },
      { stage: "upload", percent: 100 },
    ]);
    expect(seen[2]).toMatchObject({
      stage: "register",
      job: { status: "succeeded" },
    });
    expect(version.id).toBe("v1");
  });

  it("rejects with the job's refusal when the bundle is refused", async () => {
    uploadProjectFile.mockResolvedValue({ id: "f1" });
    apiFetch.mockResolvedValue({
      ...finished,
      status: "failed",
      model_version: null,
      error: { code: "bundle_too_large", message: "Too large", status: 413 },
    });

    const error = await uploadBundleVersion(
      "p1",
      "m1",
      new File(["x"], "b.zip"),
    ).catch((reason: unknown) => reason);

    expect(error).toMatchObject({
      status: 413,
      rawDetail: { code: "bundle_too_large" },
    });
  });
});
