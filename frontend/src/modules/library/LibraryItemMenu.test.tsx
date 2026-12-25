import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({ t: (value: string) => value }),
}));
const { passThrough } = vi.hoisted(() => ({
  passThrough: ({ children }: { children?: ReactNode }) => children,
}));
vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenuItem: ({ children }: { children: ReactNode }) => (
    <div role="menuitem">{children}</div>
  ),
  DropdownMenuSeparator: () => <hr />,
  DropdownMenuSub: passThrough,
  DropdownMenuSubTrigger: passThrough,
  DropdownMenuSubContent: passThrough,
}));
vi.mock("@/components/ui/context-menu", () => ({
  ContextMenuItem: ({ children }: { children: ReactNode }) => (
    <div role="menuitem">{children}</div>
  ),
  ContextMenuSeparator: () => <hr />,
  ContextMenuSub: passThrough,
  ContextMenuSubTrigger: passThrough,
  ContextMenuSubContent: passThrough,
}));

import { LibraryItemMenu } from "./LibraryItemMenu";
import type { LibraryItem, LibraryTransfer } from "./types";

function item(type: string, transfers: LibraryTransfer[]): LibraryItem {
  return {
    item_type: "asset",
    type,
    id: `${type}-id`,
    name: type,
    created_at: "2026-01-01T00:00:00Z",
    modified_at: "2026-01-01T00:00:00Z",
    starred: false,
    restricted: false,
    folder_id: null,
    path: null,
    asset: null,
    shortcut: null,
    has_subfolders: null,
    trashed_at: null,
    trash_id: null,
    days_remaining: null,
    transfers,
  };
}

function labels(items: LibraryItem[]): string[] {
  const markup = renderToStaticMarkup(
    <LibraryItemMenu
      items={items}
      trash={false}
      canWrite
      onCommand={() => undefined}
    />,
  );
  // Each item's label is its text with the icon and shortcut hint removed.
  return [...markup.matchAll(/<div role="menuitem">(.*?)<\/div>/g)].map(
    (match) =>
      match[1]
        .replace(/<svg.*?<\/svg>/g, "")
        .match(/<span class="min-w-0 flex-1 truncate">([^<]*)<\/span>/)?.[1] ??
      "",
  );
}

describe("LibraryItemMenu transfers", () => {
  it("offers copy and download for kinds the server declares", () => {
    const offered = labels([item("datatable", ["copy", "download"])]);
    expect(offered).toEqual(
      expect.arrayContaining(["Download", "Copy", "Make a copy"]),
    );
  });

  it("offers only download for a download-only kind", () => {
    const offered = labels([item("published_dataset", ["download"])]);
    expect(offered).toContain("Download");
    expect(offered).not.toContain("Make a copy");
    expect(offered).not.toContain("Copy");
  });

  it("offers neither when the server declares none", () => {
    const offered = labels([item("network_graph_projection", [])]);
    expect(offered).not.toContain("Download");
    expect(offered).not.toContain("Make a copy");
  });

  it("offers an operation for a selection only when every item supports it", () => {
    const offered = labels([
      item("datatable", ["copy", "download"]),
      item("published_dataset", ["download"]),
    ]);
    expect(offered).toContain("Download");
    expect(offered).not.toContain("Make a copy");
  });
});

describe("LibraryItemMenu grouping", () => {
  it("offers organizing commands under one Organize group", () => {
    const offered = labels([item("datatable", ["copy", "download"])]);
    expect(offered).toEqual(
      expect.arrayContaining(["Move to", "Add shortcut", "Add to Starred"]),
    );
    expect(offered.at(-1)).toBe("Move to trash");
  });

  it("names the star action for an already starred selection", () => {
    const starred = { ...item("datatable", ["copy"]), starred: true };
    expect(labels([starred])).toContain("Remove from Starred");
  });
});

describe("LibraryItemMenu tags and note", () => {
  const asset = {
    id: "datatable-id",
    kind: "datatable",
    tags: [],
  } as unknown as LibraryItem["asset"];

  it("offers tags and note for one asset", () => {
    expect(labels([{ ...item("datatable", []), asset }])).toContain(
      "Tags and note",
    );
  });

  it("leaves it out for folders and multi-item selections", () => {
    expect(labels([item("folder", [])])).not.toContain("Tags and note");
    expect(
      labels([
        { ...item("datatable", []), asset },
        { ...item("datatable", []), id: "other", asset },
      ]),
    ).not.toContain("Tags and note");
  });
});
