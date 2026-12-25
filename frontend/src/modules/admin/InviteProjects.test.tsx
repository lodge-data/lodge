// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { InviteProjects, type ProjectSelections } from "./InviteProjects";

const apiFetch = vi.hoisted(() => vi.fn());
const listMembers = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/modules/members/api", () => ({ listMembers }));

const host = document.createElement("div");
const root = createRoot(host);
let selected: ProjectSelections = {};
function Form() {
  const [projects, setProjects] = useState<ProjectSelections>({});
  selected = projects;
  return (
    <InviteProjects
      tenantId="t1"
      selections={projects}
      onChange={setProjects}
    />
  );
}
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockResolvedValue([
    {
      id: "p1",
      name: "First",
      tenant_id: "t1",
      effective_capabilities: ["project.member.manage"],
    },
    {
      id: "p2",
      name: "Second",
      tenant_id: "t1",
      effective_capabilities: ["project.member.manage"],
    },
    {
      id: "p3",
      name: "Other tenant",
      tenant_id: "t2",
      effective_capabilities: ["project.member.manage"],
    },
    {
      id: "p4",
      name: "Read only",
      tenant_id: "t1",
      effective_capabilities: ["project.read"],
    },
  ]);
  listMembers.mockResolvedValue({
    role_options: [{ id: "viewer", name: "Viewer", builtin: true }],
  });
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
it("selects multiple manageable projects and their roles", async () => {
  await act(async () => root.render(<Form />));
  expect(host.textContent).toContain("First");
  expect(host.textContent).not.toContain("Other tenant");
  expect(host.textContent).not.toContain("Read only");
  const checks = host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
  await act(async () => checks[0].click());
  await act(async () => checks[1].click());
  const roles = host.querySelectorAll("select");
  await act(async () => {
    roles[0].value = "viewer";
    roles[0].dispatchEvent(new Event("change", { bubbles: true }));
  });
  await act(async () => {
    roles[1].value = "viewer";
    roles[1].dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(selected).toEqual({ p1: "viewer", p2: "viewer" });
  await act(async () => checks[0].click());
  expect(selected).toEqual({ p2: "viewer" });
});
it("shows role-loading failures and allows a retry", async () => {
  listMembers.mockRejectedValueOnce(new Error("Roles unavailable"));
  await act(async () => root.render(<Form />));
  const check = host.querySelector(
    'input[type="checkbox"]',
  ) as HTMLInputElement;
  await act(async () => check.click());
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Roles unavailable",
  );
  expect(selected.p1).toBeNull();
  await act(async () => check.click());
  await act(async () => check.click());
  expect(host.querySelector('[role="alert"]')).toBeNull();
  expect(host.textContent).toContain("Viewer");
});
