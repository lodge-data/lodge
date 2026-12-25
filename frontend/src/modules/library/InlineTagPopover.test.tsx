// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AssetTagView } from "@/modules/workspace/api";

const api = vi.hoisted(() => ({
  fetchProjectTagLabels: vi.fn(async (): Promise<AssetTagView[]> => [
    { label: "Touchpoints", color: "#64748b" },
    { label: "Client Ready", color: "#16a34a" },
  ]),
  createAssetTag: vi.fn(
    async (
      _projectId: string,
      body: { asset_kind: string; asset_id: string; label: string; color?: string },
    ): Promise<AssetTagView> => ({ label: body.label, color: body.color ?? null }),
  ),
  deleteAssetTagByLabel: vi.fn(async () => undefined),
}));

const bulkApi = vi.hoisted(() => ({
  renameProjectTag: vi.fn(async () => ({ renamed: 1, merged: 0 })),
  recolorProjectTag: vi.fn(async () => ({ recolored_count: 1 })),
  deleteProjectTagLabel: vi.fn(async () => ({ deleted_count: 1 })),
}));

vi.mock("@/modules/workspace/api", () => api);
vi.mock("@/modules/workspace/tagBulkApi", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...bulkApi,
}));

const { InlineTagPopover } = await import("./InlineTagPopover");

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("InlineTagPopover", () => {
  it("toggles an existing tag on click and removes an applied tag", async () => {
    const onChanged = vi.fn();
    await act(async () => {
      root.render(
        <InlineTagPopover
          projectId="proj-1"
          targets={[
            {
              kind: "app_workspace",
              id: "app-1",
              tags: [{ label: "Touchpoints", color: "#64748b" }],
            },
          ]}
          onChanged={onChanged}
          trigger={
            <button type="button" data-testid="open-inline-tags">
              Touchpoints
            </button>
          }
        />,
      );
    });

    const trigger = container.querySelector(
      '[data-testid="open-inline-tags"]',
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    await flush();

    const addOption = document.body.querySelector(
      '[data-testid="inline-tag-option-Client Ready"]',
    ) as HTMLButtonElement;
    expect(addOption).toBeTruthy();

    await act(async () => {
      addOption.click();
    });
    await flush();
    expect(api.createAssetTag).toHaveBeenCalledWith("proj-1", {
      asset_kind: "app_workspace",
      asset_id: "app-1",
      label: "Client Ready",
    });
    expect(onChanged).toHaveBeenCalledTimes(1);

    const removeOption = document.body.querySelector(
      '[data-testid="inline-tag-option-Touchpoints"]',
    ) as HTMLButtonElement;
    await act(async () => {
      removeOption.click();
    });
    await flush();
    expect(api.deleteAssetTagByLabel).toHaveBeenCalledWith(
      "proj-1",
      "app_workspace",
      "app-1",
      "Touchpoints",
    );
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it("bulk-applies a tag across multiple selected assets", async () => {
    const onChanged = vi.fn();
    await act(async () => {
      root.render(
        <InlineTagPopover
          projectId="proj-1"
          targets={[
            {
              kind: "app_workspace",
              id: "app-1",
              tags: [{ label: "Touchpoints", color: "#64748b" }],
            },
            {
              kind: "document",
              id: "doc-2",
              tags: [],
            },
          ]}
          onChanged={onChanged}
          trigger={
            <button type="button" data-testid="open-bulk-tags">
              Bulk tags
            </button>
          }
        />,
      );
    });

    const trigger = container.querySelector(
      '[data-testid="open-bulk-tags"]',
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    await flush();

    // Touchpoints is on app-1 but missing on doc-2 -> clicking adds it only to doc-2.
    const option = document.body.querySelector(
      '[data-testid="inline-tag-option-Touchpoints"]',
    ) as HTMLButtonElement;
    await act(async () => {
      option.click();
    });
    await flush();
    expect(api.createAssetTag).toHaveBeenCalledTimes(1);
    expect(api.createAssetTag).toHaveBeenCalledWith("proj-1", {
      asset_kind: "document",
      asset_id: "doc-2",
      label: "Touchpoints",
    });
  });

  it("edits an existing tag name and color, and deletes a tag project-wide", async () => {
    const onChanged = vi.fn();
    await act(async () => {
      root.render(
        <InlineTagPopover
          projectId="proj-1"
          targets={[
            {
              kind: "app_workspace",
              id: "app-1",
              tags: [{ label: "Touchpoints", color: "#64748b" }],
            },
          ]}
          onChanged={onChanged}
          trigger={
            <button type="button" data-testid="open-edit-tags">
              Touchpoints
            </button>
          }
        />,
      );
    });

    const trigger = container.querySelector(
      '[data-testid="open-edit-tags"]',
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    await flush();

    const editBtn = document.body.querySelector(
      '[data-testid="inline-tag-edit-btn-Touchpoints"]',
    ) as HTMLButtonElement;
    expect(editBtn).toBeTruthy();
    await act(async () => {
      editBtn.click();
    });
    await flush();

    const nameInput = document.body.querySelector(
      '[data-testid="inline-tag-edit-name"]',
    ) as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )?.set;
    await act(async () => {
      setter?.call(nameInput, "Key Touchpoints");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const blueSwatch = document.body.querySelector(
      '[data-testid="inline-tag-edit-color-#2563eb"]',
    ) as HTMLButtonElement;
    await act(async () => {
      blueSwatch.click();
    });

    const saveBtn = document.body.querySelector(
      '[data-testid="inline-tag-save"]',
    ) as HTMLButtonElement;
    await act(async () => {
      saveBtn.click();
    });
    await flush();

    expect(bulkApi.renameProjectTag).toHaveBeenCalledWith(
      "proj-1",
      "Touchpoints",
      "Key Touchpoints",
    );
    expect(bulkApi.recolorProjectTag).toHaveBeenCalledWith(
      "proj-1",
      "Key Touchpoints",
      "#2563eb",
    );
    expect(onChanged).toHaveBeenCalledTimes(1);

    // Now reopen edit on the renamed tag and delete it everywhere.
    const editRenamed = document.body.querySelector(
      '[data-testid="inline-tag-edit-btn-Key Touchpoints"]',
    ) as HTMLButtonElement;
    await act(async () => {
      editRenamed.click();
    });
    await flush();

    const deleteBtn = document.body.querySelector(
      '[data-testid="inline-tag-delete"]',
    ) as HTMLButtonElement;
    await act(async () => {
      deleteBtn.click();
    });
    const confirmBtn = document.body.querySelector(
      '[data-testid="inline-tag-confirm-delete"]',
    ) as HTMLButtonElement;
    await act(async () => {
      confirmBtn.click();
    });
    await flush();

    expect(bulkApi.deleteProjectTagLabel).toHaveBeenCalledWith(
      "proj-1",
      "Key Touchpoints",
    );
    expect(onChanged).toHaveBeenCalledTimes(2);
  });
});
