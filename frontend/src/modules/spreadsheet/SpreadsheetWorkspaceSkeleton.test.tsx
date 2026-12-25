import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SpreadsheetWorkspaceSkeleton } from "./SpreadsheetWorkspaceSkeleton";

describe("SpreadsheetWorkspaceSkeleton", () => {
  it("keeps the spreadsheet frame visible while the workspace hydrates", () => {
    const markup = renderToStaticMarkup(<SpreadsheetWorkspaceSkeleton />);

    expect(markup).toContain('role="status"');
    expect(markup).toContain('aria-label="Loading spreadsheet"');
    expect(markup).toContain("grid-cols-[3rem_repeat(8,minmax(7rem,1fr))]");
  });

  it("omits duplicate chrome while table rows load inside the workspace", () => {
    const fullMarkup = renderToStaticMarkup(
      <SpreadsheetWorkspaceSkeleton />,
    );
    const gridOnlyMarkup = renderToStaticMarkup(
      <SpreadsheetWorkspaceSkeleton includeChrome={false} />,
    );

    expect(gridOnlyMarkup.length).toBeLessThan(fullMarkup.length);
    expect(gridOnlyMarkup).toContain('aria-label="Loading spreadsheet"');
  });
});
