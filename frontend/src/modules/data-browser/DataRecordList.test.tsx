// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { DataRecordList } from "./DataRecordList";

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: () => ({
    getVirtualItems: () => [{ index: 0, start: 0 }, { index: 1, start: 48 }],
    getTotalSize: () => 96,
    scrollToIndex: vi.fn(),
  }),
}));

it("shows the kind icon alongside an avatar when one is available", async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  const container = document.createElement("div");
  const root = createRoot(container);
  const records = [
    { id: "1", name: "With picture", entity_type_icon: "user", avatar_url: "https://example.test/avatar.png", updated_at: "2026-01-01" },
    { id: "2", name: "Without picture", entity_type_icon: "user", avatar_url: null, updated_at: "2026-01-01" },
  ] as AssetDescriptor[];
  await act(async () => root.render(
    <DataRecordList records={records} selected={new Set()} setSelected={vi.fn()}
      onSelect={vi.fn()} onOpen={vi.fn()} loading={false} loadingMore={false}
      hasMore={false} error="" onMore={vi.fn()} types={[]} sort="name"
      direction="asc" onSort={vi.fn()} onDetails={vi.fn()} />,
  ));
  const rows = container.querySelectorAll('[data-library-item]');
  expect(rows).toHaveLength(2);
  expect(rows[0].querySelector("svg")).not.toBeNull();
  expect(rows[0].querySelector("img")?.getAttribute("src")).toBe("https://example.test/avatar.png");
  expect(rows[1].querySelector("svg")).not.toBeNull();
  expect(rows[1].querySelector("img")).toBeNull();
  await act(async () => root.unmount());
});
