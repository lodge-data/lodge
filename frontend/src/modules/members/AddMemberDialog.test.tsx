// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AddMemberDialog } from "./AddMemberDialog";

const apiFetch = vi.hoisted(() => vi.fn());
const access = vi.hoisted(() => ({
  canManageUsers: true,
  systemAdmin: false,
  homeTenant: "t-1" as string | null,
}));
vi.mock("@/api/client", () => ({
  apiFetch,
  ApiRequestError: class ApiRequestError extends Error {},
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: (capability: string) =>
      capability === "tenant.user.manage" && access.canManageUsers,
    systemAdmin: access.systemAdmin,
  }),
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: "me", tenant_id: access.homeTenant } }),
}));
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() },
}));

const host = document.createElement("div");
document.body.appendChild(host);
const root = createRoot(host);
const roles = [{ id: "role-member", name: "Member", builtin: true }];
const onClose = vi.fn();
const onMembersChanged = vi.fn();

let lookupRows: Array<{ id: string; email: string; display_name: string | null }>;
let inviteResponse: Record<string, unknown>;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  access.canManageUsers = true;
  access.systemAdmin = false;
  access.homeTenant = "t-1";
  lookupRows = [];
  inviteResponse = {
    email: "new@example.com",
    password_setup_path: null,
    password_setup_expires_at: "2026-11-06T00:00:00Z",
    setup_email_sent: true,
    setup_email_error: null,
  };
  apiFetch.mockImplementation((path: string, init?: RequestInit) => {
    if (path.includes("/members/user-lookup")) return Promise.resolve(lookupRows);
    if (path === "/admin/users" && init?.method === "POST")
      return Promise.resolve(inviteResponse);
    if (path.endsWith("/members") && init?.method === "POST")
      return Promise.resolve({});
    return Promise.reject(new Error(`unexpected ${path}`));
  });
});

afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

async function renderDialog(memberEmails: string[] = []) {
  await act(async () =>
    root.render(
      <AddMemberDialog
        open
        onClose={onClose}
        projectId="p-1"
        projectTenantId="t-1"
        roles={roles}
        memberEmails={new Set(memberEmails)}
        onMembersChanged={onMembersChanged}
      />,
    ),
  );
}

async function typeSearch(value: string) {
  const input = document.querySelector<HTMLInputElement>("#member-user-search")!;
  const setValue = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )!.set!;
  await act(async () => {
    setValue.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  // Let the 250ms lookup debounce fire and its promise settle.
  await act(() => new Promise((resolve) => setTimeout(resolve, 300)));
}

function buttonWithText(text: string): HTMLButtonElement | undefined {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent?.includes(text),
  );
}

async function click(button: HTMLButtonElement | undefined) {
  expect(button).toBeDefined();
  await act(async () => button!.click());
}

it("invites a new email and grants the project role in one request", async () => {
  await renderDialog();
  await typeSearch("new@example.com");
  await click(buttonWithText("Invite new@example.com as a new user"));
  await click(buttonWithText("Send invite"));

  const invite = apiFetch.mock.calls.find(([path]) => path === "/admin/users");
  expect(JSON.parse(invite![1].body)).toEqual({
    email: "new@example.com",
    display_name: "new",
    projects: [{ project_id: "p-1", role_id: "role-member" }],
  });
  expect(onMembersChanged).toHaveBeenCalledTimes(1);
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("keeps the setup link on screen when no email was sent", async () => {
  inviteResponse = {
    ...inviteResponse,
    setup_email_sent: false,
    password_setup_path: "/setup-password?token=abc",
  };
  await renderDialog();
  await typeSearch("new@example.com");
  await click(buttonWithText("Invite new@example.com as a new user"));
  await click(buttonWithText("Send invite"));

  expect(onMembersChanged).toHaveBeenCalledTimes(1);
  expect(onClose).not.toHaveBeenCalled();
  const link = document.querySelector<HTMLInputElement>("input[readonly]");
  expect(link?.value).toBe(
    new URL("/setup-password?token=abc", window.location.origin).toString(),
  );
  await click(buttonWithText("Done"));
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("keeps the setup link when the page reloads members after the invite", async () => {
  inviteResponse = {
    ...inviteResponse,
    setup_email_sent: false,
    password_setup_path: "/setup-password?token=abc",
  };
  await renderDialog();
  await typeSearch("new@example.com");
  await click(buttonWithText("Invite new@example.com as a new user"));
  await click(buttonWithText("Send invite"));

  // The page's refresh hands the dialog a new roles array with equal content.
  await act(async () =>
    root.render(
      <AddMemberDialog
        open
        onClose={onClose}
        projectId="p-1"
        projectTenantId="t-1"
        roles={roles.map((role) => ({ ...role }))}
        memberEmails={new Set(["new@example.com"])}
        onMembersChanged={onMembersChanged}
      />,
    ),
  );
  expect(document.querySelector<HTMLInputElement>("input[readonly]")?.value).toContain(
    "token=abc",
  );
});

it("does not offer an invite without the user-management capability", async () => {
  access.canManageUsers = false;
  await renderDialog();
  await typeSearch("new@example.com");

  expect(buttonWithText("as a new user")).toBeUndefined();
  expect(document.body.textContent).toContain(
    "An organization admin can invite new people.",
  );
});

it("does not offer an invite for someone already on the project", async () => {
  await renderDialog(["new@example.com"]);
  await typeSearch("New@Example.com");

  expect(buttonWithText("as a new user")).toBeUndefined();
  expect(document.body.textContent).toContain(
    "That person is already a member of this project.",
  );
});

it("offers the existing account instead of an invite on an exact match", async () => {
  lookupRows = [{ id: "u-1", email: "new@example.com", display_name: "New" }];
  await renderDialog();
  await typeSearch("new@example.com");

  expect(buttonWithText("as a new user")).toBeUndefined();
  await click(buttonWithText("New"));
  await click(buttonWithText("Add"));
  expect(apiFetch).toHaveBeenCalledWith(
    "/projects/p-1/members",
    expect.objectContaining({ method: "POST" }),
  );
  expect(apiFetch.mock.calls.some(([path]) => path === "/admin/users")).toBe(false);
});

it("asks for a full email before offering an invite", async () => {
  await renderDialog();
  await typeSearch("jordan");

  expect(buttonWithText("as a new user")).toBeUndefined();
  expect(document.body.textContent).toContain(
    "Enter a full email address to invite someone new.",
  );
});

it("does not offer an invite into another organization's project", async () => {
  access.homeTenant = "t-guest";
  await renderDialog();
  await typeSearch("new@example.com");

  expect(buttonWithText("as a new user")).toBeUndefined();
  expect(document.body.textContent).toContain(
    "An organization admin can invite new people.",
  );
});

it("offers a system admin an invite into any organization's project", async () => {
  access.systemAdmin = true;
  access.homeTenant = null;
  await renderDialog();
  await typeSearch("new@example.com");

  expect(buttonWithText("Invite new@example.com as a new user")).toBeDefined();
});

it("closes without offering a password link for a shared account", async () => {
  inviteResponse = { ...inviteResponse, setup_email_sent: false };
  await renderDialog();
  await typeSearch("new@example.com");
  await click(buttonWithText("Invite new@example.com as a new user"));
  await click(buttonWithText("Send invite"));
  expect(onMembersChanged).toHaveBeenCalledTimes(1);
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(document.querySelector("input[readonly]")).toBeNull();
});
