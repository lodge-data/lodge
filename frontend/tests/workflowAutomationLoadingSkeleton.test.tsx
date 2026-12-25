import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { WorkflowAutomationLoadingSkeleton } from "@/modules/research-agent/workspaces/WorkflowAutomationLoadingSkeleton";

describe("WorkflowAutomationLoadingSkeleton", () => {
  it("renders a canvas-shaped pipeline loading state without a visible spinner", () => {
    const html = renderToStaticMarkup(<WorkflowAutomationLoadingSkeleton />);

    expect(html).toContain('data-testid="workflow-automation-loading-skeleton"');
    expect(html).toContain('aria-label="Loading pipeline"');
    expect(html).toContain("bg-[radial-gradient");
    expect(html).not.toContain("animate-spin");
  });
});
