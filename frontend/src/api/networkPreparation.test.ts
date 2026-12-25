// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { handleNetworkPreparation, NETWORK_PREPARATION_EVENT } from "./networkPreparation";
import { apiReadScope, invalidateApiReads } from "./readScope";

const pending = () => Response.json({ detail: {
  code: "network_analysis_pending", project_id: "p",
  artifact_request: { id: "job", status: "queued", stage: "queued" },
}}, { status: 202 });

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("polls persisted progress before retrying the original read", async () => {
  const events: string[] = [];
  const listener = (event: Event) => events.push((event as CustomEvent).detail.request.status);
  window.addEventListener(NETWORK_PREPARATION_EVENT, listener);
  const read = vi.fn()
    .mockResolvedValueOnce({ artifact_request: { id: "job", status: "running", rows_processed: 8 } })
    .mockResolvedValueOnce({ artifact_request: { id: "job", status: "succeeded" } })
    .mockResolvedValueOnce({ nodes: ["fresh"] });
  const result = handleNetworkPreparation(pending(), "/network/graph", {}, read);
  await vi.advanceTimersByTimeAsync(2_000);
  expect(await result).toEqual({ nodes: ["fresh"] });
  expect(events).toEqual(["queued", "running", "succeeded"]);
  expect(read.mock.calls.map(call => call[0])).toEqual([
    "/network/graph/binary/artifact-requests/job",
    "/network/graph/binary/artifact-requests/job", "/network/graph",
  ]);
  window.removeEventListener(NETWORK_PREPARATION_EVENT, listener);
});

it("stops after cancellation without fetching an old graph", async () => {
  const read = vi.fn().mockResolvedValue({ artifact_request: { id: "job", status: "cancelled" } });
  const result = handleNetworkPreparation(pending(), "/network/graph", {}, read);
  const rejected = expect(result).rejects.toThrow("Network analysis cancelled");
  await vi.advanceTimersByTimeAsync(1_000);
  await rejected;
  expect(read).toHaveBeenCalledTimes(1);
});

it("rejects a credential or branch change before exposing preparation metadata", async () => {
  const scope = apiReadScope();
  invalidateApiReads();
  const read = vi.fn();
  await expect(handleNetworkPreparation(pending(), "/network/graph", {}, read, scope))
    .rejects.toMatchObject({ name: "AbortError" });
  expect(read).not.toHaveBeenCalled();
});

it("aborts polling when its reader unmounts", async () => {
  const controller = new AbortController();
  const read = vi.fn();
  const result = handleNetworkPreparation(pending(), "/network/graph", { signal: controller.signal }, read);
  const rejected = expect(result).rejects.toMatchObject({ name: "AbortError" });
  await vi.advanceTimersByTimeAsync(0);
  controller.abort();
  await rejected;
  expect(read).not.toHaveBeenCalled();
});

it("leaves unrelated accepted responses unchanged", async () => {
  expect(await handleNetworkPreparation(Response.json({ run: "queued" }, { status: 202 }),
    "/other", {}, vi.fn())).toEqual({ run: "queued" });
});
