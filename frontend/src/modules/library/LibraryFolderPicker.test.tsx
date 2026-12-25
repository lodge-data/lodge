// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LibraryFolderPicker } from "./LibraryFolderPicker";

const api = vi.hoisted(() => {
  const folder = (id: string, names: string[], inMyFiles = false) => ({
    id,
    name: names[names.length - 1],
    parent_id: null,
    is_root: id === "root-id",
    restricted: false,
    starred: false,
    kind: "folder",
    in_my_files: inMyFiles,
    path: {
      segments: names.map((name, index) => ({
        id: index === names.length - 1 ? id : `parent-${index}`,
        name,
        kind: "folder",
      })),
    },
  });
  const folders: Record<string, ReturnType<typeof folder>> = {
    root: folder("root-id", ["Shared files"]),
    "root-id": folder("root-id", ["Shared files"]),
    "mine-id": folder("mine-id", ["My files"], true),
  };
  return {
    folders,
    folder,
    libraryApi: {
      myFiles: vi.fn(async () => folders["mine-id"]),
      folder: vi.fn(async (_project: string, id: string) => folders[id]),
      tree: vi.fn(async () => []),
      createFolder: vi.fn(
        async (_project: string, parent: string, name: string) => {
          const created = folder("reports-id", ["Shared files", name]);
          folders["reports-id"] = created;
          expect(parent).toBe("root-id");
          return created;
        },
      ),
    },
  };
});

vi.mock("./api", () => ({ libraryApi: api.libraryApi }));

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
});

function button(name: string): HTMLButtonElement {
  const found = Array.from(document.querySelectorAll("button")).find(
    (element) => element.textContent?.trim() === name,
  );
  if (!found) throw new Error(`No button ${name}`);
  return found;
}

function type(input: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )!.set!.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("LibraryFolderPicker", () => {
  it("creates a folder inline and chooses it", async () => {
    const onChoose = vi.fn().mockResolvedValue(undefined);
    await act(async () =>
      root.render(
        <LibraryFolderPicker
          projectId="p1"
          title="Location"
          onChoose={onChoose}
          onClose={vi.fn()}
        />,
      ),
    );
    await act(async () => button("New folder").click());
    const input = document.querySelector<HTMLInputElement>(
      'input[aria-label="New folder name"]',
    )!;
    await act(async () => type(input, "Reports"));
    await act(async () => input.form!.requestSubmit());
    expect(api.libraryApi.createFolder).toHaveBeenCalledWith(
      "p1",
      "root-id",
      "Reports",
    );
    expect(
      document.querySelector('nav[aria-label="Destination path"]')?.textContent,
    ).toContain("Reports");
    await act(async () => button("Choose this folder").click());
    expect(onChoose).toHaveBeenCalledWith(
      expect.objectContaining({ id: "reports-id" }),
    );
  });

  it("hides My files and refuses a private folder when the destination must be shared", async () => {
    const onChoose = vi.fn();
    await act(async () =>
      root.render(
        <LibraryFolderPicker
          projectId="p1"
          title="Outputs land in"
          initialFolder="mine-id"
          sharedOnly
          onChoose={onChoose}
          onClose={vi.fn()}
        />,
      ),
    );
    expect(api.libraryApi.myFiles).not.toHaveBeenCalled();
    expect(document.querySelector('[role="tablist"]')).toBeNull();
    expect(button("Choose this folder").disabled).toBe(true);
  });

  it("does not submit the create form it was opened from", async () => {
    const outerSubmit = vi.fn((event: { preventDefault: () => void }) =>
      event.preventDefault(),
    );
    await act(async () =>
      root.render(
        <form onSubmit={outerSubmit}>
          <LibraryFolderPicker
            projectId="p1"
            title="Location"
            onChoose={vi.fn()}
            onClose={vi.fn()}
          />
        </form>,
      ),
    );
    await act(async () => button("New folder").click());
    const input = document.querySelector<HTMLInputElement>(
      'input[aria-label="New folder name"]',
    )!;
    await act(async () => type(input, "Reports"));
    await act(async () => input.form!.requestSubmit());
    expect(api.libraryApi.createFolder).toHaveBeenCalledOnce();
    expect(outerSubmit).not.toHaveBeenCalled();
  });
});
