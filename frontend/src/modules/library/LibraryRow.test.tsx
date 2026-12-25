// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (value: string, vars?: Record<string, unknown>) =>
      vars
        ? value.replace(/\{(\w+)\}/g, (_, key: string) => String(vars[key]))
        : value,
  }),
}));

import { LibraryListRow, type RowContext } from "./LibraryRow";
import { formatModified, modifiedBounds } from "./libraryFormat";
import type { LibraryItem } from "./types";

function item(overrides: Partial<LibraryItem> = {}): LibraryItem {
  return {
    item_type: "asset",
    type: "datatable",
    id: "table-1",
    name: "Revenue.csv",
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
    transfers: ["copy", "download"],
    ...overrides,
  };
}

function rowContext(overrides: Partial<RowContext> = {}): RowContext {
  return {
    trash: false,
    canWrite: true,
    owner: () => ({ label: "Ada", mine: true }),
    command: vi.fn(),
    prepareMenu: vi.fn(),
    menu: null,
    ...overrides,
  };
}

const hosts: HTMLElement[] = [];
afterEach(() => {
  for (const host of hosts.splice(0)) host.remove();
});

async function render(target: LibraryItem, row: RowContext, onClick = vi.fn()) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  hosts.push(host);
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <LibraryListRow
        item={target}
        domId="row"
        itemKey="asset:table-1"
        selected={false}
        focused={false}
        row={row}
        height={48}
        onClick={onClick}
      />,
    ),
  );
  return { host, onClick };
}

describe("Library row quick actions", () => {
  it("stars the hovered row itself without selecting it", async () => {
    const row = rowContext();
    const target = item();
    const { host, onClick } = await render(target, row);
    const star = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Add to Starred"]',
    );
    expect(star).not.toBeNull();
    await act(async () => star!.click());
    expect(row.command).toHaveBeenCalledWith(target, "star");
    expect(onClick).not.toHaveBeenCalled();
  });

  it("offers download only where the server declares it", async () => {
    const { host } = await render(item({ transfers: [] }), rowContext());
    expect(host.querySelector('button[aria-label="Download"]')).toBeNull();
    expect(host.querySelector('button[aria-label="Share"]')).not.toBeNull();
  });

  it("hides rename from people who cannot edit", async () => {
    const { host } = await render(item(), rowContext({ canWrite: false }));
    expect(host.querySelector('button[aria-label="Rename"]')).toBeNull();
  });

  it("shows restore and delete forever in the trash", async () => {
    const row = rowContext({ trash: true });
    const target = item({ trash_id: "trash-1", days_remaining: 12 });
    const { host } = await render(target, row);
    expect(host.querySelector('button[aria-label="Share"]')).toBeNull();
    const restore = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Restore"]',
    );
    await act(async () => restore!.click());
    expect(row.command).toHaveBeenCalledWith(target, "restore");
    expect(host.textContent).toContain("12 days left");
  });

  it("keeps per-row buttons out of the tab order", async () => {
    const { host } = await render(item(), rowContext());
    const buttons = [...host.querySelectorAll("button")];
    expect(buttons.length).toBeGreaterThan(0);
    expect(buttons.every((button) => button.tabIndex === -1)).toBe(true);
  });

  it("shows tags in their column and colored dots beside the name, outside the tab order", async () => {
    const tags = ["client data", "feeds ontology", "ontology", "unused"].map(
      (label) => ({ label, color: null }),
    );
    const { host, onClick } = await render(
      item({
        asset: {
          id: "table-1",
          kind: "datatable",
          tags,
        } as unknown as LibraryItem["asset"],
        note: "Raw roster tab.",
      }),
      rowContext(),
    );
    // The Tags column caps at two chips; the rest wait behind its +N card.
    expect(
      [...host.querySelectorAll('[data-testid="tag-chip"]')].map((chip) =>
        chip.getAttribute("data-label"),
      ),
    ).toEqual(["client data", "feeds ontology"]);
    const [beside, column] = [
      ...host.querySelectorAll<HTMLButtonElement>(
        '[data-testid="asset-note-hover"]',
      ),
    ];
    expect(
      [...beside.querySelectorAll('[data-testid="tag-dot"]')].map((dot) =>
        dot.getAttribute("data-label"),
      ),
    ).toEqual(["client data", "feeds ontology", "ontology", "unused"]);
    expect(column.textContent).toContain("+2");
    expect([beside.tabIndex, column.tabIndex]).toEqual([-1, -1]);
    await act(async () => beside.click());
    expect(onClick).not.toHaveBeenCalled();
  });

  it("opens tags and note from the row's hover actions", async () => {
    const row = rowContext();
    const target = item({
      asset: {
        id: "table-1",
        kind: "datatable",
        tags: [],
      } as unknown as LibraryItem["asset"],
    });
    const { host } = await render(target, row);
    const action = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Tags and note"]',
    );
    await act(async () => action!.click());
    expect(row.command).toHaveBeenCalledWith(target, "annotate");
  });

  it("offers tags and note only on assets the person can edit", async () => {
    const asset = {
      id: "table-1",
      kind: "datatable",
      tags: [],
    } as unknown as LibraryItem["asset"];
    const readOnly = await render(
      item({ asset }),
      rowContext({ canWrite: false }),
    );
    expect(
      readOnly.host.querySelector('button[aria-label="Tags and note"]'),
    ).toBeNull();
    const folder = await render(item({ asset: null }), rowContext());
    expect(
      folder.host.querySelector('button[aria-label="Tags and note"]'),
    ).toBeNull();
  });

  it("names the owner as me for the person's own items", async () => {
    const { host } = await render(item(), rowContext());
    expect(host.textContent).toContain("me");
  });
});

describe("Library dates", () => {
  const now = new Date(2026, 9, 23, 15, 0);

  it("shows the time for today, the day this year, and the year otherwise", () => {
    expect(
      formatModified(new Date(2026, 9, 23, 9, 5).toISOString(), now),
    ).toMatch(/9:05/);
    expect(formatModified(new Date(2026, 2, 4).toISOString(), now)).not.toMatch(
      /2026/,
    );
    expect(formatModified(new Date(2025, 2, 4).toISOString(), now)).toMatch(
      /2025/,
    );
  });

  it("bounds last year to the previous calendar year", () => {
    const range = modifiedBounds("last-year", now);
    expect(new Date(range.after).getFullYear()).toBe(2025);
    expect(new Date(range.before!).getFullYear()).toBe(2026);
    expect(modifiedBounds("week", now).before).toBeUndefined();
  });
});
