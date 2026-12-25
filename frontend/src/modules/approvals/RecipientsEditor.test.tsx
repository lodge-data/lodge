import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { RecipientsEditor } from "./RecipientsEditor";

/** No jsdom/@testing-library in this repo, so the editor is pinned via
 *  static-markup rendering (same convention as ApprovalsBadge.test.tsx). The
 *  interactive add/remove/update behavior is covered by the pure helpers in
 *  operationReview.test.ts. */
const RECIPIENTS = JSON.stringify([
  { name: "Fr. Quennell", email: "priest@example.org", role: "priest" },
  { name: "Jane Doe", email: "principal@stmary.org", role: "principal" },
]);

describe("RecipientsEditor", () => {
  it("renders one prefilled row per recipient plus an add control", () => {
    const html = renderToStaticMarkup(
      <RecipientsEditor id="recipients" value={RECIPIENTS} disabled={false} onChange={() => {}} />,
    );
    // Every recipient's name/email/role is prefilled into its row.
    expect(html).toContain('value="priest@example.org"');
    expect(html).toContain('value="principal@stmary.org"');
    expect(html).toContain('value="Fr. Quennell"');
    expect(html).toContain('value="Jane Doe"');
    // Two rows, each with an accessible remove control, plus the add control.
    expect(html).toContain('aria-label="Remove recipient 1"');
    expect(html).toContain('aria-label="Remove recipient 2"');
    expect(html).toContain('aria-label="Recipient 1 email"');
    expect(html).toContain("Add recipient");
  });

  it("shows an empty-state prompt and the add control when the list is empty", () => {
    const html = renderToStaticMarkup(
      <RecipientsEditor id="recipients" value="[]" disabled={false} onChange={() => {}} />,
    );
    expect(html).toContain("No recipients yet");
    expect(html).toContain("Add recipient");
    expect(html).not.toContain('aria-label="Remove recipient 1"');
  });

  it("disables every control when disabled", () => {
    const html = renderToStaticMarkup(
      <RecipientsEditor id="recipients" value={RECIPIENTS} disabled={true} onChange={() => {}} />,
    );
    // Inputs and buttons render disabled so a readonly/busy card can't be edited.
    expect(html).toContain("disabled");
    expect(html.match(/disabled/g)?.length ?? 0).toBeGreaterThanOrEqual(6);
  });
});
