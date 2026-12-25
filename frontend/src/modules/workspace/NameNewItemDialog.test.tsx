// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { defineText } from "@/lib/i18n";

import { NameNewItemDialog } from "./NameNewItemDialog";

const folders = vi.hoisted(() => {
  const folder = (id: string, names: string[]) => ({
    id,
    name: names[names.length - 1],
    parent_id: null,
    is_root: id === "root-id",
    restricted: false,
    starred: false,
    kind: "folder",
    in_my_files: false,
    path: {
      segments: names.map((name, index) => ({
        id: index === names.length - 1 ? id : `parent-${index}`,
        name,
        kind: "folder",
      })),
    },
  });
  return {
    root: folder("root-id", ["Shared files"]),
    reports: folder("reports-id", ["Shared files", "Reports"]),
  };
});

vi.mock("@/modules/library/api", () => ({
  libraryApi: {
    folder: vi.fn(async (_projectId: string, id: string) => {
      if (id === "root") return folders.root;
      if (id === folders.reports.id) return folders.reports;
      throw new Error("Folder not found");
    }),
  },
}));

const naming = {
  title: defineText("New pipeline"),
  defaultName: defineText("Untitled pipeline"),
};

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
});

function nameInput(): HTMLInputElement {
  return document.querySelector<HTMLInputElement>("#name-new-item")!;
}

function typeName(value: string) {
  const input = nameInput();
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("NameNewItemDialog", () => {
  it("prefills the default name and creates nothing until submitted", async () => {
    const onCreate = vi.fn().mockResolvedValue(undefined);
    await act(async () =>
      root.render(<NameNewItemDialog projectId="p1" naming={naming} onCancel={vi.fn()} onCreate={onCreate} />),
    );
    expect(document.body.textContent).toContain("New pipeline");
    expect(nameInput().value).toBe("Untitled pipeline");
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("creates with the typed name when the form is submitted with Enter", async () => {
    const onCreate = vi.fn().mockResolvedValue(undefined);
    await act(async () =>
      root.render(<NameNewItemDialog projectId="p1" naming={naming} onCancel={vi.fn()} onCreate={onCreate} />),
    );
    await act(async () => typeName("  Game video to possessions  "));
    await act(async () => nameInput().form!.requestSubmit());
    expect(onCreate).toHaveBeenCalledWith("Game video to possessions", "root-id");
  });

  it("cancels on Escape without creating", async () => {
    const onCreate = vi.fn();
    const onCancel = vi.fn();
    await act(async () =>
      root.render(<NameNewItemDialog projectId="p1" naming={naming} onCancel={onCancel} onCreate={onCreate} />),
    );
    await act(async () =>
      nameInput().dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })),
    );
    expect(onCancel).toHaveBeenCalledOnce();
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("keeps the dialog open and shows the error when creating fails", async () => {
    const onCreate = vi.fn().mockRejectedValue(new Error("Name already used"));
    await act(async () =>
      root.render(<NameNewItemDialog projectId="p1" naming={naming} onCancel={vi.fn()} onCreate={onCreate} />),
    );
    await act(async () => nameInput().form!.requestSubmit());
    expect(document.querySelector('[role="alert"]')?.textContent).toBe("Name already used");
    expect(nameInput()).not.toBeNull();
  });

  it("does not submit an empty name", async () => {
    const onCreate = vi.fn();
    await act(async () =>
      root.render(<NameNewItemDialog projectId="p1" naming={naming} onCancel={vi.fn()} onCreate={onCreate} />),
    );
    await act(async () => typeName("   "));
    await act(async () => nameInput().form!.requestSubmit());
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("shows the project root as the default location", async () => {
    await act(async () =>
      root.render(
        <NameNewItemDialog projectId="p1" naming={naming} onCancel={vi.fn()} onCreate={vi.fn()} />,
      ),
    );
    expect(destinationPath()).toBe("Shared files");
  });

  it("creates in the folder being browsed", async () => {
    const onCreate = vi.fn().mockResolvedValue(undefined);
    await act(async () =>
      root.render(
        <NameNewItemDialog
          projectId="p1"
          defaultFolderId="reports-id"
          naming={naming}
          onCancel={vi.fn()}
          onCreate={onCreate}
        />,
      ),
    );
    expect(destinationPath()).toBe("Shared files / Reports");
    await act(async () => nameInput().form!.requestSubmit());
    expect(onCreate).toHaveBeenCalledWith("Untitled pipeline", "reports-id");
  });

  it("falls back to the project root when the browsed folder is gone", async () => {
    const onCreate = vi.fn().mockResolvedValue(undefined);
    await act(async () =>
      root.render(
        <NameNewItemDialog
          projectId="p1"
          defaultFolderId="trashed-id"
          naming={naming}
          onCancel={vi.fn()}
          onCreate={onCreate}
        />,
      ),
    );
    expect(destinationPath()).toBe("Shared files");
    await act(async () => nameInput().form!.requestSubmit());
    expect(onCreate).toHaveBeenCalledWith("Untitled pipeline", "root-id");
  });
});

function destinationPath(): string | undefined {
  return document.querySelector('[data-testid="create-destination-path"]')?.textContent ?? undefined;
}
