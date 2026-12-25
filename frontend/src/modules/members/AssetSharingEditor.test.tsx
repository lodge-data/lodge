// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AssetSharingEditor } from "./AssetSharingEditor";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: { user_id: "me", display_name: "Me", email: "me@example.com" },
  }),
}));
vi.mock("./SharingRecipientPicker", () => ({
  SharingRecipientPicker: () => null,
}));
vi.mock("./SharingProgress", () => ({ SharingProgress: () => null }));

const host = document.createElement("div");
const root = createRoot(host);
const open = {
  general_access: "project_edit",
  restricted: false,
  edit_restricted: false,
  revision: "r1",
  recipients: [],
  latest_job_id: null,
};

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockImplementation((_path: string, init?: RequestInit) =>
    Promise.resolve(
      init?.method === "PUT"
        ? { ...open, general_access: "project_view", edit_restricted: true }
        : open,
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

it("protects editing while the project keeps viewing, naming the saver as editor", async () => {
  await act(async () => root.render(<AssetSharingEditor base="/s" />));
  const access = host.querySelector<HTMLSelectElement>(
    'select[aria-label="General access"]',
  )!;
  expect([...access.options].map((option) => option.value)).toEqual([
    "restricted",
    "project_view",
    "project_edit",
  ]);
  await act(async () => choose(access, "project_view"));
  expect(host.textContent).toContain("Me");
  expect(host.textContent).toContain("Editor");
  const save = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Save",
  )!;
  expect(save.disabled).toBe(false);
  await act(async () => save.click());
  const [, init] = apiFetch.mock.calls.find(
    ([, request]) => request?.method === "PUT",
  )!;
  expect(JSON.parse(init.body)).toEqual({
    expected_revision: "r1",
    general_access: "project_view",
    recipients: [
      { principal_kind: "user", principal_id: "me", role: "editor" },
    ],
  });
});

it("lets a restricted recipient be a viewer or an editor", async () => {
  apiFetch.mockImplementation(() =>
    Promise.resolve({
      ...open,
      general_access: "restricted",
      restricted: true,
      edit_restricted: true,
      recipients: [
        {
          principal_kind: "user",
          principal_id: "me",
          label: "Me",
          role: "editor",
        },
        {
          principal_kind: "group",
          principal_id: "interns",
          label: "Interns",
          role: "viewer",
        },
      ],
    }),
  );
  await act(async () => root.render(<AssetSharingEditor base="/s" />));
  const role = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Access for Interns"]',
  )!;
  expect(role.value).toBe("viewer");
  await act(async () => choose(role, "editor"));
  expect(role.value).toBe("editor");
});

it("asks for confirmation when the saver would lose editing", async () => {
  apiFetch.mockImplementation(() =>
    Promise.resolve({
      ...open,
      general_access: "project_view",
      edit_restricted: true,
      recipients: [
        {
          principal_kind: "group",
          principal_id: "maintainers",
          label: "Maintainers",
          role: "editor",
        },
      ],
    }),
  );
  await act(async () => root.render(<AssetSharingEditor base="/s" />));
  expect(host.textContent).toContain(
    "I understand this may remove my access or my ability to edit.",
  );
});
