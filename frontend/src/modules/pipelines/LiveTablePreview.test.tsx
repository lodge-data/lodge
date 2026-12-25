import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LiveTablePreview } from "./LiveTablePreview";

const page = vi.hoisted(() => ({
  columns: ["Visible column"],
  rows: [{ "Visible column": "Visible value" }],
  total_rows: null as number | null,
  arrival_order: true,
}));
vi.mock("@/hooks/usePolledGet", () => ({
  usePolledGet: () => ({ data: page, error: null }),
}));
describe("governed live table totals", () => {
  it("shows visible rows without inventing a total when it is unavailable", () => {
    page.total_rows = null;
    const html = renderToStaticMarkup(<LiveTablePreview datatableId="table" />);
    expect(html).toContain("Visible value");
    expect(html).toContain("Showing the newest 1");
    expect(html).not.toContain("0 rows");
    expect(html).not.toContain("null rows");
  });
  it("keeps an exact zero distinct from an unavailable total", () => {
    page.total_rows = 0;
    const html = renderToStaticMarkup(<LiveTablePreview datatableId="table" />);
    expect(html).toContain("0 rows.");
  });
});
