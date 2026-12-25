import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { ApprovalsBadge } from "./ApprovalsBadge";

/** No jsdom/@testing-library in this repo, so the badge is pinned via
 *  static-markup rendering (same convention as ErrorActionCard.test.tsx). */
describe("ApprovalsBadge", () => {
  it("renders the pending count", () => {
    const html = renderToStaticMarkup(<ApprovalsBadge count={3} />);
    expect(html).toContain("approvals-pending-badge");
    expect(html).toContain(">3<");
    expect(html).toContain('aria-label="3 pending"');
  });

  it("hides entirely when the queue is empty", () => {
    expect(renderToStaticMarkup(<ApprovalsBadge count={0} />)).toBe("");
  });

  it("hides for a negative count defensively", () => {
    expect(renderToStaticMarkup(<ApprovalsBadge count={-1} />)).toBe("");
  });

  it("caps the display at 99+", () => {
    const html = renderToStaticMarkup(<ApprovalsBadge count={150} />);
    expect(html).toContain(">99+<");
    // The accessible label still carries the true count.
    expect(html).toContain('aria-label="150 pending"');
  });
});
