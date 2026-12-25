import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { AccessChangeCard } from "./AccessChangeCard";
import type { InputRequest } from "./api";

function request(overrides: Partial<InputRequest> = {}): InputRequest {
  return {
    id: "req-1",
    project_id: "proj 1",
    engagement_id: null,
    kind: "confirm",
    title: "Approve Acme access rules",
    body: "Restrict raw touchpoint sources to administrators.",
    options: [],
    default_value: null,
    connector_type: null,
    payload: { access_change_set_id: "change-1" },
    status: "pending",
    answer: null,
    requested_by_user_id: null,
    requested_via: "mcp",
    created_at: "2026-12-21T00:00:00Z",
    answered_at: null,
    ...overrides,
  };
}

describe("AccessChangeCard", () => {
  it("links to Access Control instead of embedding approval controls in Setup", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <AccessChangeCard
          projectId="proj 1"
          request={request()}
          changeId="change-1"
        />
      </MemoryRouter>,
    );

    expect(html).toContain("Restrict raw touchpoint sources to administrators.");
    expect(html).toContain("Review in Access");
    expect(html).toContain('href="/admin/access-control?project=proj%201&amp;tab=changes"');
    expect(html).not.toContain("Approve");
    expect(html).not.toContain("Reject");
  });
});
