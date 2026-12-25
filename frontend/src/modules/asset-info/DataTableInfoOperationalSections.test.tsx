import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/modules/data-table-branches/DataTableVersionsWorkbench", () => ({
  DataTableVersionsWorkbench: () => (
    <div data-testid="mock-versions">Versions</div>
  ),
}));

vi.mock("@/modules/schema-history/SchemaHistorySection", () => ({
  SchemaHistorySection: ({ compact }: { compact?: boolean }) => (
    <div data-testid="mock-schema-history" data-compact={compact} />
  ),
}));

import { DataTableInfoWorkbench } from "./DataTableInfoOperationalSections";

describe("DataTableInfoWorkbench", () => {
  it("keeps the primary workbench and inspector side by side with versions below", () => {
    const markup = renderToStaticMarkup(
      <DataTableInfoWorkbench
        projectId={undefined}
        assetId="table-1"
        datatableName="Players"
        primaryContent={<div data-testid="primary-workbench">Details</div>}
      />,
    );

    expect(markup).toContain('data-testid="datatable-info-workbench"');
    expect(markup).toContain('data-testid="primary-workbench"');
    expect(markup).toContain("Schema history");
    expect(markup).not.toContain('data-testid="mock-schema-history"');
    expect(markup).toContain('data-testid="mock-versions"');
    expect(markup).toContain(
      "@[64rem]:grid-cols-[minmax(0,1fr)_18rem]",
    );
    expect(markup).toContain("@[64rem]:col-span-2");
  });
});
