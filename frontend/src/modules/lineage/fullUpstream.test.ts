import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/api/client", () => ({
  apiFetch: mocks.apiFetch,
  readIdentityKey: (path: string) => path,
}));

import { invalidateApiReads } from "@/api/readScope";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { fetchFullUpstream, type LineageResponse } from "./api";

const CHAIN = { nodes: [], edges: [] } as unknown as LineageResponse;
const PATH = "/assets/entity/e1/lineage?direction=upstream&full=true";

beforeEach(() => {
  invalidateApiReads();
  mocks.apiFetch.mockReset();
});

describe("fetchFullUpstream", () => {
  it("serves the value menu and the info page from one read", async () => {
    mocks.apiFetch.mockResolvedValue(CHAIN);

    const [menu, page] = await Promise.all([
      fetchFullUpstream("entity", "e1", new AbortController().signal),
      fetchFullUpstream("entity", "e1"),
    ]);

    expect(menu).toBe(CHAIN);
    expect(page).toBe(CHAIN);
    expect(mocks.apiFetch).toHaveBeenCalledTimes(1);
    expect(mocks.apiFetch).toHaveBeenCalledWith(PATH);
  });

  it("keeps reading for the next caller when one stops waiting", async () => {
    let answer: (value: LineageResponse) => void = () => {};
    mocks.apiFetch.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const closed = new AbortController();

    const menu = fetchFullUpstream("entity", "e1", closed.signal);
    closed.abort();
    await expect(menu).rejects.toBeDefined();
    const page = fetchFullUpstream("entity", "e1");
    answer(CHAIN);

    await expect(page).resolves.toBe(CHAIN);
    expect(mocks.apiFetch).toHaveBeenCalledTimes(1);
  });

  it("reads again after a write, a branch switch or a sign-in change", async () => {
    mocks.apiFetch.mockResolvedValue(CHAIN);

    await fetchFullUpstream("entity", "e1");
    invalidateApiReads();
    await fetchFullUpstream("entity", "e1");

    expect(mocks.apiFetch).toHaveBeenCalledTimes(2);
  });

  it("does not keep a failed read", async () => {
    mocks.apiFetch.mockRejectedValueOnce(new Error("offline")).mockResolvedValue(CHAIN);

    await expect(fetchFullUpstream("entity", "e1")).rejects.toThrow("offline");
    await expect(fetchFullUpstream("entity", "e1")).resolves.toBe(CHAIN);
    expect(mocks.apiFetch).toHaveBeenCalledTimes(2);
  });

  it("forgets every chain when the session ends", async () => {
    mocks.apiFetch.mockResolvedValue(CHAIN);
    publishAuthBoundary(true);
    await fetchFullUpstream("entity", "e1");

    publishAuthBoundary(false);
    publishAuthBoundary(true);
    await fetchFullUpstream("entity", "e1");

    expect(mocks.apiFetch).toHaveBeenCalledTimes(2);
  });
});
