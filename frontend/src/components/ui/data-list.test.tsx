// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { ListColumns, ListRow, SortHeader, dataTable } from "./data-list";
import { click, mount, query } from "./__tests__/mount";

const COLUMNS = "grid grid-cols-[1fr_6rem]";

describe("ListRow", () => {
  it("uses the solid selected fill, or the hover fill at rest", async () => {
    const { host } = await mount(
      <>
        <ListRow columns={COLUMNS} selected focused>
          a
        </ListRow>
        <ListRow columns={COLUMNS} selected={false}>
          b
        </ListRow>
      </>,
    );
    const [selected, rest] = host.querySelectorAll<HTMLDivElement>("div");
    expect(selected.className).toContain("bg-surface-selected");
    expect(selected.className).toContain("group-focus-visible/grid:ring-ring");
    expect(rest.className).toContain("hover:bg-surface-hover");
    expect(rest.className).not.toContain("ring-ring");
  });

  it("takes its height from density unless a virtualizer sets one", async () => {
    const { host } = await mount(
      <>
        <ListRow columns={COLUMNS} selected={false} density="compact">
          a
        </ListRow>
        <ListRow columns={COLUMNS} selected style={{ height: 56 }}>
          b
        </ListRow>
      </>,
    );
    const [compact, sized] = host.querySelectorAll<HTMLDivElement>("div");
    expect(compact.className).toContain("h-8");
    expect(compact.className).toContain(COLUMNS);
    expect(sized.className).not.toMatch(/\bh-(8|12)\b/);
    expect(sized.style.height).toBe("56px");
    expect(sized.className).toContain("bg-surface-selected");
  });

  it("passes DOM props through to the row", async () => {
    const onClick = vi.fn();
    const { host } = await mount(
      <ListRow
        columns={COLUMNS}
        selected={false}
        role="gridcell"
        data-item="x"
        onClick={onClick}
      >
        a
      </ListRow>,
    );
    const row = query(host, '[role="gridcell"]');
    expect(row.dataset.item).toBe("x");
    await click(row);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("gives native tables the same hover fill", () => {
    expect(dataTable.row).toContain("hover:bg-surface-hover");
  });
});

describe("SortHeader", () => {
  it("starts an inactive column in its first direction", async () => {
    const onSort = vi.fn();
    const { host } = await mount(
      <ListColumns columns={COLUMNS}>
        <SortHeader
          label="Modified"
          active={false}
          direction="asc"
          firstDirection="desc"
          onSort={onSort}
        />
      </ListColumns>,
    );
    const header = query(host, "button");
    expect(header.hasAttribute("aria-sort")).toBe(false);
    await click(header);
    expect(onSort).toHaveBeenCalledWith("desc");
  });

  it("flips the active column and announces its order", async () => {
    const onSort = vi.fn();
    const { host } = await mount(
      <SortHeader label="Name" active direction="asc" onSort={onSort} />,
    );
    const header = query(host, "button");
    expect(header.getAttribute("aria-sort")).toBe("ascending");
    await click(header);
    expect(onSort).toHaveBeenCalledWith("desc");
  });
});
