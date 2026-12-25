import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { branchApi, canCheckoutBranch, type ProjectBranch } from "./api";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn().mockResolvedValue([]) }));
beforeEach(() => vi.clearAllMocks());

describe("branch inspection API", () => {
  it("pins a revert to the reviewed commit and exact selection", async () => {
    await branchApi.start("branch", "revert", false, "Audited exclusion", {
      change_ids: ["one", "two"],
      expected_commit_id: "reviewed-head",
    });
    expect(
      JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body)),
    ).toEqual({
      action: "revert",
      confirm_committed: false,
      message: "Audited exclusion",
      change_ids: ["one", "two"],
      expected_commit_id: "reviewed-head",
    });
  });
  it("omits empty enums and preserves filters, commit, page, and abort signal", async () => {
    const signal = new AbortController().signal;
    await branchApi.review(
      "branch",
      {
        search: "A & B",
        state: "",
        kind: "",
        offset: 100,
        commit_id: "commit",
      },
      signal,
    );
    const [path, options] = vi.mocked(apiFetch).mock.calls[0];
    const query = new URL(path, "http://localhost").searchParams;
    expect(query.get("state")).toBeNull();
    expect(query.get("kind")).toBeNull();
    expect(query.get("search")).toBe("A & B");
    expect(query.get("offset")).toBe("100");
    expect(query.get("limit")).toBe("100");
    expect(query.get("commit_id")).toBe("commit");
    expect(options?.signal).toBe(signal);
  });
  it("sends whole-branch stage and commit through worker runs", async () => {
    await branchApi.start("branch", "stage");
    await branchApi.start(
      "branch",
      "commit",
      false,
      "Commit all staged changes",
    );
    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      "/admin/pipelines/branches/branch/merge-runs",
      "/admin/pipelines/branches/branch/merge-runs",
    ]);
    expect(
      JSON.parse(String(vi.mocked(apiFetch).mock.calls[1][1]?.body)),
    ).toEqual({
      action: "commit",
      confirm_committed: false,
      message: "Commit all staged changes",
    });
  });
  it("loads the retained catalog and pages commit history", async () => {
    await branchApi.list("project", true);
    await branchApi.commits("branch", 25);
    expect(vi.mocked(apiFetch).mock.calls[0][0]).toContain(
      "include_deleted=true",
    );
    expect(vi.mocked(apiFetch).mock.calls[1][0]).toContain(
      "commits?limit=25&offset=25",
    );
  });
  it.each(["merged", "deleted", "archived", "unknown"])(
    "rejects checkout for %s branches",
    (status) => {
      expect(canCheckoutBranch({ status } as ProjectBranch)).toBe(false);
    },
  );
  it.each(["active", "merging", "deleting"])(
    "keeps %s branches in the checkout scope",
    (status) => {
      expect(canCheckoutBranch({ status } as ProjectBranch)).toBe(true);
    },
  );
});
