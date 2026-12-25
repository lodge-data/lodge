import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import {
  TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM,
  TableRowsPreviewPager,
  TableRowsPreviewTable,
} from "./TableRowsPreviewGrid";
import { tableRowsPreviewGridRows } from "./tableRowsPreviewGridRows";
import type { TableRowsPreviewPage } from "./useTableRowsPreview";

function page(
  overrides: Partial<TableRowsPreviewPage> = {},
): TableRowsPreviewPage {
  return {
    columns: ["name", "amount"],
    rows: [{ name: "Acme", amount: 42 }],
    total_rows: 1,
    offset: 0,
    has_more: false,
    ...overrides,
  };
}

describe("tableRowsPreviewGridRows", () => {
  it("formats values and keys by the internal preview row key when present", () => {
    const rows = tableRowsPreviewGridRows(
      page({
        rows: [{ __lodge_preview_row_key: "row-9", name: "Acme", amount: 42 }],
      }),
    );
    expect(rows).toEqual([{ key: "row-9", values: ["Acme", "42"] }]);
  });

  it("falls back to id, then index, when no internal row key is present", () => {
    const rows = tableRowsPreviewGridRows(
      page({ rows: [{ id: "abc", name: "Acme", amount: 42 }] }),
    );
    expect(rows[0].key).toBe("abc");
    const byIndex = tableRowsPreviewGridRows(
      page({ rows: [{ name: "Acme", amount: 42 }] }),
    );
    expect(byIndex[0].key).toBe("0");
  });

  it("renders null/undefined/empty values as empty strings, not the literal word", () => {
    const rows = tableRowsPreviewGridRows(
      page({ rows: [{ name: null, amount: undefined }] }),
    );
    expect(rows[0].values).toEqual(["", ""]);
  });
});

describe("TableRowsPreviewPager", () => {
  it("steps back a full page, not by the last (possibly short) page's row count", () => {
    // offset=50, page size 25, but this page only has 10 rows (the last
    // page of 60 total) -- Previous must land on 25, not 50-10=40.
    const onOffsetChange = vi.fn();
    const shortLastPage = page({
      rows: Array.from({ length: 10 }, (_, i) => ({ name: `row-${i}` })),
      total_rows: 60,
      has_more: false,
    });
    const markup = renderToStaticMarkup(
      <TableRowsPreviewPager
        offset={50}
        pageSize={25}
        page={shortLastPage}
        onOffsetChange={onOffsetChange}
      />,
    );
    expect(markup).toContain("51-60 of 60");
  });

  it("disables Previous at offset 0 and Next when there is no more data", () => {
    const markup = renderToStaticMarkup(
      <TableRowsPreviewPager
        offset={0}
        pageSize={25}
        page={page({ has_more: false })}
        onOffsetChange={vi.fn()}
      />,
    );
    // Both buttons should carry the disabled attribute.
    expect(markup.match(/disabled=""/g)?.length).toBe(2);
  });
});

describe("TableRowsPreviewTable", () => {
  const columns = [
    "name",
    "amount",
    "a_very_long_column_name_that_would_overflow",
  ];
  const long = "x".repeat(400);
  const rows = [
    { key: "r1", values: ["Acme", "42", long] },
    { key: "r2", values: ["B", "", "short"] },
  ];
  const markup = renderToStaticMarkup(
    <TableRowsPreviewTable columns={columns} rows={rows} />,
  );
  const count = (pattern: RegExp) => markup.match(pattern)?.length ?? 0;

  it("puts the header and every row in ONE table sharing one fixed column template", () => {
    // One table: header and body cannot size independently.
    expect(count(/<table\b/g)).toBe(1);
    // Fixed layout: column widths come from the shared colgroup, never
    // from any one row's content, so values sit under their own header.
    expect(markup).toMatch(/<table[^>]*style="[^"]*table-layout:fixed/);
    const colgroup = markup.match(/<colgroup>(.*?)<\/colgroup>/)?.[1] ?? "";
    expect(colgroup.match(/<col\b/g)).toHaveLength(columns.length);
    expect(
      colgroup.match(
        new RegExp(`width:${TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM}rem`, "g"),
      ),
    ).toHaveLength(columns.length);
    const thead = markup.match(/<thead[^>]*>(.*?)<\/thead>/)?.[1] ?? "";
    expect(
      [...thead.matchAll(/<th\b[^>]*>([^<]*)<\/th>/g)].map((m) => m[1]),
    ).toEqual(columns);
    const tbody = markup.match(/<tbody>(.*?)<\/tbody>/)?.[1] ?? "";
    const bodyRows = [...tbody.matchAll(/<tr\b[^>]*>(.*?)<\/tr>/g)];
    expect(bodyRows).toHaveLength(rows.length);
    for (const row of bodyRows) {
      // Same cell count as the header, in the same table: one column grid.
      expect(row[1].match(/<td\b/g)).toHaveLength(columns.length);
    }
  });

  it("truncates cells with an ellipsis and keeps the full value in the title", () => {
    expect(markup).toMatch(
      new RegExp(`<td title="${long}" class="truncate[^"]*">${long}</td>`),
    );
    // An empty value gets no empty tooltip.
    expect(markup).toMatch(/<td class="truncate[^"]*"><\/td>/);
  });

  it("scrolls horizontally inside its card when the columns are wider than the card", () => {
    expect(markup).toMatch(
      /<div class="[^"]*max-w-full[^"]*overflow-x-auto[^"]*" data-testid="table-rows-preview-scroll">/,
    );
    expect(markup).toContain(
      `min-width:${columns.length * TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM}rem`,
    );
  });
});
