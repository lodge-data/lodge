import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetchStream } from "@/api/client";
import { fetchVerifiedModelVersions } from "./api";
import { fetchAllRunHistory, fetchAvailableHistory } from "./historyApi";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn(), apiFetchStream: vi.fn() }));

describe("available model history", () => {
  beforeEach(() => vi.clearAllMocks());
  it("keeps the complete admitted values and reports retained missing evidence", async () => {
    const items = [
      { id: "fresh", training_summary: { complete: "source bytes" } },
    ];
    vi.mocked(apiFetchStream).mockResolvedValue(
      new Response(JSON.stringify(items), {
        headers: {
          "X-Lodge-Missing-History-Count": "2",
          "X-Lodge-Pending-History-Count": "5",
          "X-Lodge-Restricted-History-Count": "6",
        },
      }),
    );
    expect(await fetchAvailableHistory("model", "versions")).toEqual({
      items,
      missingEvidence: 2,
      pendingVerification: 5,
      restricted: 6,
    });
    expect(apiFetchStream).toHaveBeenCalledWith(
      "/models/model/versions?available_only=true",
    );
  });

  it("surfaces current authorization failures", async () => {
    vi.mocked(apiFetchStream).mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            code: "model_content_unavailable",
            message: "Original inputs are unavailable",
          },
        }),
        { status: 403 },
      ),
    );
    await expect(fetchAvailableHistory("model", "runs")).rejects.toMatchObject({
      status: 403,
    });
  });

  it("lists only verifiable versions for pickers", async () => {
    const items = [{ id: "verified" }];
    vi.mocked(apiFetchStream).mockResolvedValue(
      new Response(JSON.stringify(items), {
        headers: { "X-Lodge-Missing-History-Count": "1" },
      }),
    );
    expect(await fetchVerifiedModelVersions("model")).toEqual(items);
    expect(apiFetchStream).toHaveBeenCalledWith(
      "/models/model/versions?available_only=true",
    );
  });

  it("reads all run pages even when some entries are withheld, pending or restricted", async () => {
    const first = Array.from({ length: 17 }, (_, index) => ({ id: `run-${index}` }));
    vi.mocked(apiFetchStream)
      .mockResolvedValueOnce(Response.json(first, { headers: { "X-Lodge-Missing-History-Count": "1", "X-Lodge-Pending-History-Count": "1", "X-Lodge-Restricted-History-Count": "1" } }))
      .mockResolvedValueOnce(Response.json([{ id: "run-18" }], { headers: { "X-Lodge-Missing-History-Count": "1" } }));
    expect(await fetchAllRunHistory("model")).toEqual({
      items: [...first, { id: "run-18" }], missingEvidence: 2, pendingVerification: 1, restricted: 1,
    });
    expect(apiFetchStream).toHaveBeenNthCalledWith(1, "/models/model/runs?available_only=true&limit=20");
    expect(apiFetchStream).toHaveBeenNthCalledWith(2, "/models/model/runs?available_only=true&limit=20&offset=20");
  });

  it("rejects invalid page counts instead of silently dropping history", async () => {
    vi.mocked(apiFetchStream).mockResolvedValueOnce(Response.json([], { headers: {
      "X-Lodge-Missing-History-Count": "-1", "X-Lodge-Pending-History-Count": "2",
    } }));
    await expect(fetchAllRunHistory("model")).rejects.toThrow("invalid verification counts");
  });

  it("reports changing pages instead of silently dropping a run", async () => {
    const first = Array.from({ length: 20 }, (_, index) => ({ id: `run-${index}` }));
    for (let attempt = 0; attempt < 3; attempt += 1) {
      vi.mocked(apiFetchStream).mockResolvedValueOnce(Response.json(first))
        .mockResolvedValueOnce(Response.json([{ id: "run-19" }]));
    }
    await expect(fetchAllRunHistory("model")).rejects.toThrow("changed while loading");
    expect(apiFetchStream).toHaveBeenCalledTimes(6);
  });

  it("restarts the snapshot when a new run shifts a page boundary", async () => {
    const first = Array.from({ length: 20 }, (_, index) => ({ id: `run-${index}` }));
    const shifted = [{ id: "new" }, ...first];
    vi.mocked(apiFetchStream).mockResolvedValueOnce(Response.json(first))
      .mockResolvedValueOnce(Response.json([{ id: "run-19" }]))
      .mockResolvedValueOnce(Response.json(shifted.slice(0, 20)))
      .mockResolvedValueOnce(Response.json(shifted.slice(20)));
    expect(await fetchAllRunHistory("model")).toEqual({
      items: shifted, missingEvidence: 0, pendingVerification: 0, restricted: 0,
    });
    expect(apiFetchStream).toHaveBeenNthCalledWith(3, "/models/model/runs?available_only=true&limit=20");
  });
});
