// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  fetchProjectWorkspace,
  type AssetDescriptor,
} from "@/modules/workspace/api";
import { invalidateApiContext, invalidateApiReads } from "@/api/readScope";
import { useDataRecords } from "./useDataRecords";
vi.mock("@/modules/workspace/api", () => ({ fetchProjectWorkspace: vi.fn() }));
let root: Root;
let current: ReturnType<typeof useDataRecords>;
let project = "first",
  type = "",
  query = "";
function Probe() {
  current = useDataRecords(project, type, query, "name");
  return (
    <output>{current.records.map((record) => record.id).join(",")}</output>
  );
}
const page = (offset: number, size: number) => ({
  assets: Array.from(
    { length: size },
    (_, index) => ({ id: `${offset + index}` }) as AssetDescriptor,
  ),
  offset,
  limit: 100,
});
const render = async () => {
  await act(async () => root.render(<Probe />));
  await act(async () => vi.runOnlyPendingTimersAsync());
};
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  vi.clearAllMocks();
  project = "first";
  type = "";
  query = "";
  root = createRoot(document.createElement("div"));
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
});
it("reads every page with bounded metadata and all record strata", async () => {
  vi.mocked(fetchProjectWorkspace)
    .mockResolvedValueOnce(page(0, 100) as never)
    .mockResolvedValueOnce(page(100, 100) as never)
    .mockResolvedValueOnce(page(200, 32) as never);
  await render();
  await act(async () => current.loadMore());
  await act(async () => current.loadMore());
  expect(current.records).toHaveLength(232);
  expect(current.hasMore).toBe(false);
  expect(
    vi.mocked(fetchProjectWorkspace).mock.calls.map((call) => call[1]?.offset),
  ).toEqual([0, 100, 200]);
  expect(vi.mocked(fetchProjectWorkspace).mock.calls[0][1]).toMatchObject({
    kind: ["entity"],
    show_all_strata: true,
    include_total: false,
    include_asset_details: false,
    include_avatars: true,
  });
});
it("retries the first page after failure", async () => {
  vi.mocked(fetchProjectWorkspace)
    .mockRejectedValueOnce(Error("Unavailable"))
    .mockResolvedValueOnce(page(0, 2) as never);
  await render();
  expect(current.error).toBe("Unavailable");
  await act(async () => current.loadMore());
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(current.records).toHaveLength(2);
  expect(current.error).toBe("");
});
it("discards late responses when the project changes", async () => {
  let resolve!: (value: never) => void;
  vi.mocked(fetchProjectWorkspace)
    .mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    )
    .mockResolvedValueOnce(page(100, 1) as never);
  await render();
  project = "second";
  await render();
  await act(async () => resolve(page(0, 10) as never));
  expect(current.records.map((record) => record.id)).toEqual(["100"]);
});
it("passes type and search filters to the server", async () => {
  type = "account";
  query = "Northstar";
  vi.mocked(fetchProjectWorkspace).mockResolvedValueOnce(page(0, 0) as never);
  await render();
  expect(vi.mocked(fetchProjectWorkspace).mock.calls[0][1]).toMatchObject({
    entity_type: ["account"],
    q: "Northstar",
  });
});
it("keeps loaded records when an unrelated write invalidates reads", async () => {
  vi.mocked(fetchProjectWorkspace).mockResolvedValueOnce(page(0, 3) as never);
  await render();
  invalidateApiReads();
  await render();
  expect(current.loading).toBe(false);
  expect(current.records).toHaveLength(3);
  expect(fetchProjectWorkspace).toHaveBeenCalledTimes(1);
});
it("reloads records when the branch or credential context changes", async () => {
  vi.mocked(fetchProjectWorkspace)
    .mockResolvedValueOnce(page(0, 3) as never)
    .mockResolvedValueOnce(page(0, 1) as never);
  await render();
  invalidateApiContext();
  await render();
  expect(current.records).toHaveLength(1);
  expect(fetchProjectWorkspace).toHaveBeenCalledTimes(2);
});
