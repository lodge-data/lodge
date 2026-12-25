import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { ResolutionDecisionToolbar } from "./ResolutionDecisionToolbar";

describe("resolution decision actions", () => {
  it("offers a new run alongside the decision filter", () => {
    const markup = renderToStaticMarkup(
      <ResolutionDecisionToolbar
        status="proposed"
        onStatusChange={vi.fn()}
        onNewRun={vi.fn()}
      />,
    );

    expect(markup).toContain("New resolution run");
    expect(markup).toContain('aria-label="Decision status"');
  });
});
