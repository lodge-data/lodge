import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { ConnectionRequiredPrompt } from "./ConnectionRequiredPrompt";
import { parseConnectionRequirement } from "./contextualConnection";

describe("ConnectionRequiredPrompt", () => {
  it("explains why an existing connection must sign in again", () => {
    const requirement = parseConnectionRequirement({
      connector_type: "google_drive",
      actions: ["google_drive.Row.move"],
      background: false,
      scopes: ["https://www.googleapis.com/auth/spreadsheets"],
      reason: "Sign in to Google again to allow spreadsheet edits.",
    });
    const html = renderToStaticMarkup(
      <ConnectionRequiredPrompt
        reason={requirement?.reason}
        onConnect={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(html).toContain("Sign in to Google again to allow spreadsheet edits.");
    expect(html).toContain("Sign in again");
  });

  it("asks for a connection when none is chosen", () => {
    const html = renderToStaticMarkup(
      <ConnectionRequiredPrompt onConnect={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(html).toContain("This action needs a connected account.");
    expect(html).toContain("Connect account");
  });
});
