import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { InputRequest } from "./api";
import { DecisionCard } from "./DecisionCard";

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: () => true }),
}));
vi.mock("./AccessChangeCard", () => ({
  AccessChangeCard: ({ changeId }: { changeId: string }) => (
    <div data-testid="access-change-card-stub">{changeId}</div>
  ),
}));
vi.mock("@/modules/connections/ConnectCard", () => ({
  ConnectCard: ({ connectorType }: { connectorType: string }) => (
    <div data-testid="connect-card-stub">{connectorType}</div>
  ),
}));

function request(overrides: Partial<InputRequest>): InputRequest {
  return {
    id: "req-1",
    project_id: "p1",
    engagement_id: null,
    kind: "choose",
    title: "Which sheet is the source of truth?",
    body: "I found two. The full explanation is long and must never be cut off at some arbitrary length.",
    options: [
      { value: "a", label: "Orders 2025", description: "Updated daily" },
      { value: "b", label: "Orders legacy" },
    ],
    default_value: "b",
    connector_type: null,
    payload: {},
    status: "pending",
    answer: null,
    requested_by_user_id: null,
    requested_via: "mcp",
    created_at: "2026-10-13T00:00:00Z",
    answered_at: null,
    ...overrides,
  };
}

function render(
  req: InputRequest,
  highlighted = false,
  seatsLeft: number | null = null,
  canAnswer = true,
) {
  return renderToStaticMarkup(
    <DecisionCard
      projectId="p1"
      request={req}
      highlighted={highlighted}
      seatsLeft={seatsLeft}
      canAnswer={canAnswer}
      onResolved={() => {}}
    />,
  );
}

describe("DecisionCard", () => {
  it("hands an access change to its own review, with no generic answer or dismiss", () => {
    const html = render(
      request({
        kind: "confirm",
        options: [],
        payload: { access_change_set_id: "change-1" },
      }),
      false,
      null,
      false,
    );
    expect(html).toContain('data-testid="access-change-card-stub"');
    expect(html).toContain("change-1");
    expect(html).not.toContain("Dismiss");
    expect(html).not.toContain(">Confirm<");
    expect(html).not.toContain("Only editors and admins can answer this.");
  });

  it("leaves an access change's summary to its review instead of repeating it", () => {
    const html = render(
      request({
        kind: "confirm",
        options: [],
        body: "Contracts follow their athlete.",
        payload: { access_change_set_id: "change-1" },
      }),
      false,
      null,
      false,
    );
    expect(html).not.toContain("Contracts follow their athlete.");
    expect(html).toContain('data-testid="access-change-card-stub"');
  });

  it("renders choose options with the default checked and the full body", () => {
    const html = render(request({}));
    expect(html).toContain("Orders 2025");
    expect(html).toContain("Updated daily");
    expect(html).toContain("must never be cut off at some arbitrary length.");
    expect(html).toContain("Asked by your AI assistant");
    expect(html.match(/checked=""/g)).toHaveLength(1);
    expect(html).toContain("Send answer");
  });

  it("renders confirm examples as a table with confirm and decline", () => {
    const html = render(
      request({
        kind: "confirm",
        options: [],
        payload: {
          examples: [{ from: "ACME Inc.", to: "ACME Incorporated" }],
        },
      }),
    );
    expect(html).toContain("<table");
    expect(html).toContain("ACME Incorporated");
    expect(html).toContain("Confirm");
    expect(html).toContain("Decline");
  });

  it("renders free text with the default prefilled", () => {
    const html = render(
      request({
        kind: "free_text",
        options: [],
        default_value: "Use fiscal year",
      }),
    );
    expect(html).toContain("<textarea");
    expect(html).toContain("Use fiscal year");
  });

  it("renders the invite form prefilled from the payload", () => {
    const html = render(
      request({
        kind: "invite",
        options: [],
        payload: { email: "pat@example.com", role: "admin" },
      }),
    );
    expect(html).toContain('value="pat@example.com"');
    expect(html).toContain("Invite");
  });

  it("explains when no seats remain for an invite", () => {
    const html = render(request({ kind: "invite", options: [] }), false, 0);
    expect(html).toContain("Every seat on your plan is in use");
  });

  it("renders the connect card for a connector type", () => {
    const html = render(
      request({ kind: "connect", options: [], connector_type: "gmail" }),
    );
    expect(html).toContain("connect-card-stub");
    expect(html).toContain("gmail");
  });

  it("marks the card a notification pointed at", () => {
    expect(render(request({}), true)).toContain('data-highlighted="true"');
    expect(render(request({}), false)).toContain('data-highlighted="false"');
  });

  it("always offers a dismiss", () => {
    expect(render(request({}))).toContain("Dismiss");
  });

  it("hides answer and dismiss controls for viewers without write access", () => {
    const html = render(request({}), false, null, false);
    expect(html).not.toContain("Dismiss");
    expect(html).not.toContain("<button");
    expect(html).toContain("Only editors and admins can answer this.");
  });
});
