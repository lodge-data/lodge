import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, apiFetchStream } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchStream: vi.fn(),
}));

vi.mock("@/api/client", () => {
  class ApiRequestError extends Error {
    status: number;
    rawDetail?: unknown;
    constructor(init: { status: number; message: string; rawDetail?: unknown }) {
      super(init.message);
      this.status = init.status;
      this.rawDetail = init.rawDetail;
    }
  }
  return { ApiRequestError, apiFetch, apiFetchStream };
});

import { ApiRequestError } from "@/api/client";
import {
  buildModelSource,
  deleteSourceFile,
  draftRunKinds,
  fetchRunLog,
  isRevisionConflict,
  saveSourceFile,
  startModelSource,
} from "./modelSourceApi";

beforeEach(() => {
  apiFetch.mockReset();
  apiFetchStream.mockReset();
});

describe("model source requests", () => {
  it("encodes each path segment and sends the revision the edit was made against", async () => {
    apiFetch.mockResolvedValue({});

    await saveSourceFile("m1", "pkg/my file.py", "print(1)", 4);
    await deleteSourceFile("m1", "pkg/a.py", 5);

    expect(apiFetch).toHaveBeenNthCalledWith(1, "/models/m1/source/files/pkg/my%20file.py", {
      method: "PUT",
      body: JSON.stringify({ content: "print(1)", expected_revision: 4 }),
    });
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      "/models/m1/source/files/pkg/a.py?expected_revision=5",
      { method: "DELETE" },
    );
  });

  it("starts from either a version or the template, never both", async () => {
    apiFetch.mockImplementation((url: string, init?: { method?: string }) => {
      if (init?.method === "POST") return Promise.resolve(finishedJob(url));
      return Promise.resolve({ revision: 1, files: {} });
    });

    await startModelSource("m1", { versionId: "v1" }, 0);
    await startModelSource("m1", { template: true }, 2);
    await buildModelSource("m1", 3);

    const bodies = apiFetch.mock.calls
      .filter(([, init]) => init?.method === "POST")
      .map(([, init]) => JSON.parse(init.body));
    expect(bodies).toEqual([
      { expected_revision: 0, version_id: "v1" },
      { expected_revision: 2, template: true },
      { expected_revision: 3 },
    ]);
  });

  it("returns the started source and the built version once their jobs finish", async () => {
    apiFetch.mockImplementation((url: string, init?: { method?: string }) => {
      if (init?.method === "POST") return Promise.resolve(finishedJob(url));
      return Promise.resolve({ revision: 7, files: { "a.py": "" } });
    });

    const started = await startModelSource("m1", { template: true }, 0);
    const built = await buildModelSource("m1", 7);

    expect(started.revision).toBe(7);
    expect(apiFetch).toHaveBeenCalledWith("/models/m1/source", { signal: undefined });
    expect(built.id).toBe("v9");
  });
});

function finishedJob(url: string) {
  const build = url.endsWith("/build");
  return {
    id: "j1",
    model_id: "m1",
    operation: build ? "build_source" : "start_source",
    status: "succeeded",
    phase: "Complete",
    bytes_done: 1,
    bytes_total: 1,
    cancel_requested: false,
    error: null,
    model_version: build ? { id: "v9", version: 9 } : null,
    source_revision: build ? null : 7,
    created_at: "2026-11-15T00:00:00Z",
    completed_at: "2026-11-15T00:00:01Z",
  };
}

describe("fetchRunLog", () => {
  it("returns the text, and null for a run with no log", async () => {
    apiFetchStream.mockResolvedValueOnce(new Response("loading\n", { status: 200 }));
    apiFetchStream.mockResolvedValueOnce(new Response("{}", { status: 404 }));

    expect(await fetchRunLog("r1")).toBe("loading\n");
    expect(await fetchRunLog("r2")).toBeNull();
  });

  it("raises on any other failure", async () => {
    apiFetchStream.mockResolvedValue(new Response("boom", { status: 503 }));

    await expect(fetchRunLog("r1")).rejects.toMatchObject({ status: 503 });
  });
});

describe("draftRunKinds", () => {
  it("reads the kinds a draft's manifest offers", () => {
    expect(
      draftRunKinds(JSON.stringify({ entrypoints: { train: ["python", "t.py"], evaluate: [] } })),
    ).toEqual(["evaluate", "train"]);
    expect(draftRunKinds(JSON.stringify({ entrypoints: { evaluate: [] } }))).toEqual(["evaluate"]);
  });

  it("offers nothing for a manifest that is missing, unreadable, or predicts only", () => {
    expect(draftRunKinds(undefined)).toEqual([]);
    expect(draftRunKinds("{not json")).toEqual([]);
    expect(draftRunKinds("{}")).toEqual([]);
    expect(draftRunKinds(JSON.stringify({ entrypoints: [] }))).toEqual([]);
  });
});

describe("isRevisionConflict", () => {
  it("recognises only the stale-revision refusal", () => {
    const conflict = new ApiRequestError({
      status: 409,
      message: "changed",
      rawDetail: { code: "source_revision_conflict" },
    });
    const other = new ApiRequestError({
      status: 409,
      message: "other",
      rawDetail: { code: "bundle_already_registered" },
    });

    expect(isRevisionConflict(conflict)).toBe(true);
    expect(isRevisionConflict(other)).toBe(false);
    expect(isRevisionConflict(new Error("x"))).toBe(false);
  });
});
