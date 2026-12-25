import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { BulkActionBar } from "./BulkActionBar";

/** No jsdom/@testing-library in this repo, so the bar is pinned via
 *  static-markup rendering (same convention as ApprovalsBadge.test.tsx). */
function render(overrides: Partial<Parameters<typeof BulkActionBar>[0]> = {}) {
  return renderToStaticMarkup(
    <BulkActionBar
      selectedCount={3}
      visibleCount={10}
      deletableCount={2}
      archivableCount={3}
      onSelectAll={() => {}}
      onClear={() => {}}
      onDelete={() => {}}
      onArchive={() => {}}
      {...overrides}
    />,
  );
}

describe("BulkActionBar", () => {
  it("renders an archive action with the archivable count", () => {
    const html = render();
    expect(html).toContain('data-testid="bulk-archive"');
    expect(html).toContain("Archive 3");
  });

  it("disables archive when every selected asset is already archived", () => {
    const html = render({ archivableCount: 0 });
    const archiveButton = html
      .split("<button")
      .find((segment) => segment.includes('data-testid="bulk-archive"'));
    expect(archiveButton).toBeDefined();
    expect(archiveButton).toContain("disabled");
    expect(html).toContain("Every selected asset is already archived");
  });

  it("keeps delete alongside archive with its own count", () => {
    const html = render();
    expect(html).toContain('data-testid="bulk-delete"');
    expect(html).toContain("Delete 2");
  });

  it("disables both actions while a bulk operation is running", () => {
    const html = render({ disabled: true, status: "Archiving: 8 of 38" });
    const buttons = html.match(/<button[^>]*disabled[^>]*>/g) ?? [];
    expect(buttons.length).toBeGreaterThanOrEqual(2);
    expect(html).toContain('data-testid="bulk-action-status"');
    expect(html).toContain("Archiving: 8 of 38");
    expect(html).toContain('role="status"');
  });
});
