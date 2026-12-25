// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiKeyIssueDialog } from "./ApiKeyIssueDialog";
import { OPERATOR_SCOPES } from "./apiKeyScopePresets";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => api);

const pending = () => new Promise<never>(() => {});
let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.clearAllMocks();
});

async function open(scopes: () => Promise<unknown>, projects: () => Promise<unknown>) {
  api.apiFetch.mockImplementation((path: string) =>
    path === "/api-keys/scopes" ? scopes() : projects(),
  );
  await act(async () => {
    root.render(
      <ApiKeyIssueDialog
        open
        issuing={false}
        onOpenChange={vi.fn()}
        onIssue={vi.fn()}
      />,
    );
  });
}

const operator = () =>
  [...document.querySelectorAll("button")].find(
    (button) => button.textContent === "Agent operator",
  )!;
const checked = () =>
  document.querySelectorAll('input[type="checkbox"]:checked').length;

describe("ApiKeyIssueDialog", () => {
  it("lists permissions while the project list is still loading", async () => {
    await open(
      async () => OPERATOR_SCOPES.map((name) => ({ name, description: name })),
      pending,
    );
    expect(checked()).toBe(OPERATOR_SCOPES.length);
    await act(async () => operator().click());
    expect(checked()).toBe(OPERATOR_SCOPES.length);
  });

  it("does not let a preset clear the permissions before they load", async () => {
    await open(pending, async () => []);
    expect(operator().disabled).toBe(true);
  });

  it("reads project names without their record counts", async () => {
    await open(async () => [], async () => []);
    expect(api.apiFetch).toHaveBeenCalledWith("/admin/projects?view=summary");
  });
});
