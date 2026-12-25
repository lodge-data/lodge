// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GroupMemberInvite } from "./GroupMemberInvite";
import type { Group } from "./AdminGroups";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));

const host = document.createElement("div");
const root = createRoot(host);
const group: Group = {
  id: "g1",
  tenant_id: "t1",
  name: "Team",
  description: null,
  created_by: null,
  created_at: "2026-10-28T00:00:00Z",
  updated_at: "2026-10-28T00:00:00Z",
  member_count: 0,
  project_grant_count: 0,
};

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockResolvedValue({
    email: "new.person@example.com",
    password_setup_path: "/set-password?token=abc",
    setup_email_sent: false,
    setup_email_error: null,
  });
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function render(email: string, hasAccount = false, isSystemAdmin = true) {
  return act(async () =>
    root.render(
      <GroupMemberInvite
        email={email}
        hasAccount={hasAccount}
        group={group}
        isSystemAdmin={isSystemAdmin}
        onInvited={() => Promise.resolve()}
        onError={vi.fn()}
      />,
    ),
  );
}

it("offers an invite only for an email without an account", async () => {
  await render("new.person");
  expect(host.textContent).toBe("");
  await render("existing@example.com", true);
  expect(host.textContent).toBe("");
  await render("new.person@example.com");
  expect(host.textContent).toContain("Invite new.person@example.com to Team");
});

it("creates the account inside the group and keeps the setup link visible", async () => {
  await render("new.person@example.com");
  const button = host.querySelector("button")!;
  await act(async () => button.click());
  expect(apiFetch).toHaveBeenCalledWith("/admin/users", {
    method: "POST",
    body: JSON.stringify({
      email: "new.person@example.com",
      display_name: "new.person",
      tenant_id: "t1",
      group_ids: ["g1"],
    }),
  });
  // The person now has an account; the result stays until dismissed.
  await render("new.person@example.com", true);
  expect(host.textContent).toContain("Send them this one-time setup link");
  expect(host.textContent).toContain("/set-password?token=abc");
});
