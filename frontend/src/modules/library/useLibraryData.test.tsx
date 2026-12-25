// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useLibraryData, type LibraryView } from "./useLibraryData";
import { libraryApi, type LibraryItem } from "./api";
import { invalidateApiContext, invalidateApiReads } from "@/api/readScope";
import { ApiRequestError } from "@/api/response";

vi.mock("./api", () => ({
  libraryApi: { children: vi.fn(), search: vi.fn() },
}));
let root: Root;
let element: HTMLDivElement;
let current: ReturnType<typeof useLibraryData>;
let collection: LibraryView = "folder";
let collectionFolder = "root";
function Proof() {
  current = useLibraryData({
    projectId: "project",
    folderId: collectionFolder,
    view: collection,
    search: { q: "" },
    sort: "name",
    direction: "asc",
  });
  return (
    <output>
      {current.items.length}:{String(current.loading)}
    </output>
  );
}
const rows = (start: number, length: number) =>
  Array.from(
    { length },
    (_, index) =>
      ({
        id: String(start + index),
        type: "document",
        name: `Document ${start + index}`,
      }) as LibraryItem,
  );
const page = (offset: number, items: LibraryItem[], has_more: boolean) => ({
  folder: null,
  items,
  offset,
  limit: 100,
  has_more,
});
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  vi.clearAllMocks();
  collection = "folder";
  collectionFolder = "root";
  invalidateApiReads();
  element = document.createElement("div");
  document.body.append(element);
  root = createRoot(element);
});
afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
  vi.useRealTimers();
});
const render = async () => {
  await act(async () => root.render(<Proof />));
  await act(async () => vi.runOnlyPendingTimersAsync());
};

it("advances the server page cursor even when overlapping records are deduplicated", async () => {
  vi.mocked(libraryApi.children)
    .mockResolvedValueOnce(page(0, rows(0, 100), true) as never)
    .mockResolvedValueOnce(page(100, rows(90, 100), true) as never)
    .mockResolvedValueOnce(page(200, rows(190, 30), false) as never);
  await render();
  await act(async () => current.loadMore());
  expect(current.items).toHaveLength(190);
  await act(async () => current.loadMore());
  expect(current.items).toHaveLength(220);
  expect(
    vi.mocked(libraryApi.children).mock.calls.map((call) => call[2]?.offset),
  ).toEqual([0, 100, 200]);
  expect(current.hasMore).toBe(false);
});

it("paints a recent first page on remount while revalidating and holds pagination until it finishes", async () => {
  vi.mocked(libraryApi.children).mockResolvedValueOnce(
    page(0, rows(0, 100), true) as never,
  );
  await render();
  await act(async () => root.unmount());
  root = createRoot(element);
  let finish!: (value: never) => void;
  vi.mocked(libraryApi.children).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  await render();
  expect(element.textContent).toBe("100:false");
  await act(async () => current.loadMore());
  expect(libraryApi.children).toHaveBeenCalledTimes(2);
  await act(async () => finish(page(0, rows(0, 100), false) as never));
  expect(current.hasMore).toBe(false);
});

it("does not reuse a page after a read-scope change", async () => {
  vi.mocked(libraryApi.children).mockResolvedValueOnce(
    page(0, rows(0, 10), false) as never,
  );
  await render();
  await act(async () => root.unmount());
  invalidateApiReads();
  root = createRoot(element);
  vi.mocked(libraryApi.children).mockReturnValueOnce(new Promise(() => {}));
  await render();
  expect(element.textContent).toBe("0:true");
});

it("loads Apps within the chosen shared or personal collection", async () => {
  collection = "apps";
  vi.mocked(libraryApi.search).mockResolvedValue(page(0, [], false) as never);
  await render();
  expect(libraryApi.search).toHaveBeenLastCalledWith(
    "project",
    expect.objectContaining({ folder_id: "root", kind: ["app_workspace"] }),
    expect.any(AbortSignal),
  );
  collectionFolder = "personal-folder";
  await render();
  expect(libraryApi.search).toHaveBeenLastCalledWith(
    "project",
    expect.objectContaining({
      folder_id: "personal-folder",
      kind: ["app_workspace"],
    }),
    expect.any(AbortSignal),
  );
  expect(libraryApi.children).not.toHaveBeenCalled();
});

it("keeps loaded rows on selection after a write, but clears them on context changes", async () => {
  vi.mocked(libraryApi.children)
    .mockResolvedValueOnce(page(0, rows(0, 100), true) as never)
    .mockResolvedValueOnce(page(100, rows(100, 10), false) as never)
    .mockReturnValue(new Promise(() => {}));
  await render();
  await act(async () => current.loadMore());
  const loaded = current.items;
  invalidateApiReads();
  await render();
  expect(current.items).toBe(loaded);
  expect(element.textContent).toBe("110:false");
  expect(libraryApi.children).toHaveBeenCalledTimes(2);
  invalidateApiContext();
  await render();
  expect(element.textContent).toBe("0:true");
  expect(libraryApi.children).toHaveBeenCalledTimes(3);
});

it("refreshes after a write in place: rows stay up, every loaded page is re-read", async () => {
  vi.mocked(libraryApi.children)
    .mockResolvedValueOnce(page(0, rows(0, 100), true) as never)
    .mockResolvedValueOnce(page(100, rows(100, 10), false) as never);
  await render();
  await act(async () => current.loadMore());
  expect(current.items).toHaveLength(110);
  let first!: (value: never) => void;
  vi.mocked(libraryApi.children)
    .mockReturnValueOnce(
      new Promise((resolve) => {
        first = resolve;
      }),
    )
    .mockResolvedValueOnce(page(100, rows(101, 9), false) as never);
  await act(async () => current.refresh());
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(element.textContent).toBe("110:false");
  await act(async () => current.loadMore());
  await act(async () => first(page(0, rows(0, 100), true) as never));
  expect(element.textContent).toBe("109:false");
  expect(current.hasMore).toBe(false);
  expect(
    vi
      .mocked(libraryApi.children)
      .mock.calls.map((call) => [call[2]?.offset, call[2]?.limit]),
  ).toEqual([
    [0, 100],
    [100, 100],
    [0, 200],
    [100, 200],
  ]);
});

it("keeps the rows on screen when an in-place refresh fails", async () => {
  vi.mocked(libraryApi.children)
    .mockResolvedValueOnce(page(0, rows(0, 5), false) as never)
    .mockRejectedValueOnce(new Error("offline"));
  await render();
  await act(async () => current.refresh());
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(element.textContent).toBe("5:false");
  expect(current.error).toContain("offline");
});

it("drops the rows when an in-place refresh is refused", async () => {
  vi.mocked(libraryApi.children)
    .mockResolvedValueOnce(page(0, rows(0, 5), false) as never)
    .mockRejectedValueOnce(
      new ApiRequestError({ status: 403, message: "Forbidden" } as never),
    );
  await render();
  await act(async () => current.refresh());
  await act(async () => vi.runOnlyPendingTimersAsync());
  expect(element.textContent).toBe("0:false");
  expect(current.error).toBeTruthy();
});
