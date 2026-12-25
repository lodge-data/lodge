// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GroupProjectAccess } from "./GroupProjectAccess";
import type { Group, GroupProjectGrant } from "./AdminGroups";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => () => Promise.resolve(true),
}));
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
  apiFetch.mockImplementation((path: string, init?: RequestInit) =>
    Promise.resolve(
      path === "/projects"
        ? [
            {
              id: "p1",
              name: "Tempo study",
              tenant_id: "t1",
              effective_capabilities: ["project.group.grant"],
            },
            {
              id: "p2",
              name: "Other organization",
              tenant_id: "t2",
              effective_capabilities: ["project.group.grant"],
            },
            {
              id: "p3",
              name: "Read only",
              tenant_id: "t1",
              effective_capabilities: ["project.read"],
            },
          ]
        : init?.method
          ? {}
          : {
              role_options: [
                { id: "viewer", name: "Viewer", builtin: true },
                { id: "editor", name: "Editor", builtin: true },
              ],
            },
    ),
  );
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function choose(select: HTMLSelectElement, value: string) {
  select.value = value;
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

it("grants only the group's organization projects, by role id", async () => {
  const onChanged = vi.fn(() => Promise.resolve());
  await act(async () =>
    root.render(
      <GroupProjectAccess
        group={group}
        grants={[]}
        loading={false}
        canManage
        onChanged={onChanged}
        onError={vi.fn()}
      />,
    ),
  );
  const project = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Project"]',
  )!;
  expect([...project.options].map((option) => option.textContent)).toEqual([
    "Choose a project",
    "Tempo study",
  ]);
  await act(async () => choose(project, "p1"));
  const role = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Role"]',
  )!;
  await act(async () => choose(role, "editor"));
  const add = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Add",
  )!;
  await act(async () => add.click());
  expect(apiFetch).toHaveBeenCalledWith("/projects/p1/group-grants", {
    method: "POST",
    body: JSON.stringify({ group_id: "g1", role_id: "editor" }),
  });
  expect(onChanged).toHaveBeenCalled();
});

it("shows an existing grant by its role name and changes it by id", async () => {
  const grant: GroupProjectGrant = {
    id: "gr1",
    project_id: "p1",
    project_name: "Tempo study",
    role: "member",
    role_id: "editor",
    role_name: "Editor",
    added_by: null,
    added_at: "2026-10-28T00:00:00Z",
    can_manage: true,
  };
  await act(async () =>
    root.render(
      <GroupProjectAccess
        group={group}
        grants={[grant]}
        loading={false}
        canManage
        onChanged={vi.fn(() => Promise.resolve())}
        onError={vi.fn()}
      />,
    ),
  );
  const select = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Change Tempo study access"]',
  )!;
  expect(select.value).toBe("editor");
  await act(async () => choose(select, "viewer"));
  expect(apiFetch).toHaveBeenCalledWith("/projects/p1/group-grants", {
    method: "POST",
    body: JSON.stringify({ group_id: "g1", role_id: "viewer" }),
  });
});

it("offers nothing to grant for a group without an organization", async () => {
  await act(async () =>
    root.render(
      <GroupProjectAccess
        group={{ ...group, tenant_id: null }}
        grants={[]}
        loading={false}
        canManage
        onChanged={vi.fn(() => Promise.resolve())}
        onError={vi.fn()}
      />,
    ),
  );
  expect(host.querySelector('select[aria-label="Project"]')).toBeNull();
});
