// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryTree } from "./LibraryTree";
import { libraryApi } from "./api";
import type { TreeNode } from "./types";
import { ApiRequestError } from "@/api/response";

vi.mock("./api", () => ({
  libraryApi: { tree: vi.fn(), myFiles: vi.fn() },
}));

const node = (id: string, name: string, has_children = false): TreeNode => ({
  id,
  name,
  parent_id: null,
  has_children,
  restricted: false,
  kind: "folder",
});
let root: Root;
let element: HTMLDivElement;
const draw = (revision: number) =>
  act(async () =>
    root.render(
      <LibraryTree
        projectId="project"
        folderId="root"
        view="folder"
        revision={revision}
        navigate={() => {}}
        onDrop={() => {}}
        newMenu={null}
      />,
    ),
  );
const names = () =>
  [...element.querySelectorAll('[role="treeitem"] span.truncate')].map(
    (span) => span.textContent,
  );
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  vi.mocked(libraryApi.myFiles).mockResolvedValue(null as never);
  element = document.createElement("div");
  document.body.append(element);
  root = createRoot(element);
});
afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
});

it("keeps open folders on screen while a write re-reads them", async () => {
  vi.mocked(libraryApi.tree).mockResolvedValueOnce([
    node("a", "Alpha"),
    node("b", "Beta"),
  ]);
  await draw(0);
  expect(names()).toEqual(expect.arrayContaining(["Alpha", "Beta"]));
  let finish!: (value: TreeNode[]) => void;
  vi.mocked(libraryApi.tree).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  await draw(1);
  expect(names()).toEqual(expect.arrayContaining(["Alpha", "Beta"]));
  await act(async () => finish([node("a", "Alpha")]));
  expect(names()).toContain("Alpha");
  expect(names()).not.toContain("Beta");
  expect(libraryApi.tree).toHaveBeenCalledTimes(2);
});

it("drops a folder's children when its re-read is refused", async () => {
  vi.mocked(libraryApi.tree).mockResolvedValueOnce([node("a", "Alpha")]);
  await draw(0);
  expect(names()).toContain("Alpha");
  vi.mocked(libraryApi.tree).mockRejectedValue(
    new ApiRequestError({ status: 403, message: "Forbidden" } as never),
  );
  await draw(1);
  expect(names()).not.toContain("Alpha");
  expect(libraryApi.tree).toHaveBeenCalledTimes(3);
});
