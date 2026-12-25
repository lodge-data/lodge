import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { PersonalGmailLogin } from "@/modules/admin/integrations/api";
import { GmailLoginPicker } from "./PersonalEmailSenderSection";

function login(overrides: Partial<PersonalGmailLogin> = {}): PersonalGmailLogin {
  return {
    id: "login-1",
    display_name: "Gmail",
    status: "active",
    can_send: true,
    project_id: "project-1",
    created_at: "2026-11-01T12:00:00Z",
    ...overrides,
  };
}

function render(
  logins: PersonalGmailLogin[],
  selectedId: string,
  saved: { id: string | null; address: string | null } = { id: null, address: null },
): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <GmailLoginPicker
        logins={logins}
        selectedId={selectedId}
        onSelect={() => undefined}
        savedId={saved.id}
        savedAddress={saved.address}
      />
    </MemoryRouter>,
  );
}

describe("GmailLoginPicker", () => {
  it("sends someone with no Gmail login to connect one", () => {
    const html = render([], "");
    expect(html).toContain('data-testid="personal-gmail-none"');
    expect(html).toContain('href="/connections/gmail/connect"');
    expect(html).not.toContain("App Password");
  });

  it("shows the saved mailbox for the chosen login", () => {
    const html = render([login()], "login-1", {
      id: "login-1",
      address: "person@gmail.com",
    });
    expect(html).toContain("Sends as person@gmail.com through Gmail.");
    expect(html).not.toContain('data-testid="personal-gmail-needs-send"');
  });

  it("links a read-only login to its connection page to allow sending", () => {
    const html = render([login({ can_send: false })], "login-1");
    expect(html).toContain('data-testid="personal-gmail-needs-send"');
    expect(html).toContain("Allow sending");
    expect(html).toContain(
      'href="/projects/project-1/connections?connection_account=login-1"',
    );
  });

  it("asks for a reconnect when the login expired", () => {
    const html = render(
      [login({ can_send: false, status: "expired", project_id: null })],
      "login-1",
    );
    expect(html).toContain("Reconnect");
    expect(html).toContain('href="/connections/gmail/connect"');
  });
});
