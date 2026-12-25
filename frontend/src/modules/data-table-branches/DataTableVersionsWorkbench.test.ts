import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// "Preview this version" used to call `PUT /tables/{id}/checkout`, silently
// re-pinning the calling user's branch checkout to the historical
// transaction as a side effect of merely looking at it -- a personal view
// setting saved without the user asking for it. The fix moved the preview
// to the read-only `/tables/{id}/preview?as_of_transaction=...` endpoint via
// VersionRowsPreviewDialog / useTableRowsPreview, which never calls the
// checkout write endpoints. These are cheap regression guards against that
// side effect creeping back in.
describe("data-table version preview stays side-effect free", () => {
  it("DataTableVersionsWorkbench no longer imports the checkout write endpoints", () => {
    const source = readFileSync(
      new URL("./DataTableVersionsWorkbench.tsx", import.meta.url),
      "utf-8",
    );
    expect(source).not.toContain("getTableCheckout");
    expect(source).not.toContain("setTableCheckout");
  });

  it("VersionRowsPreviewDialog reads through the preview endpoint only, never the checkout endpoints", () => {
    const source = readFileSync(
      new URL("./VersionRowsPreviewDialog.tsx", import.meta.url),
      "utf-8",
    );
    expect(source).not.toContain("getTableCheckout");
    expect(source).not.toContain("setTableCheckout");
    expect(source).toContain("useTableRowsPreview");
  });
});
