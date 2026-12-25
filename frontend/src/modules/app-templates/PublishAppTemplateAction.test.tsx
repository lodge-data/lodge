// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PublishAppTemplateAction } from "./PublishAppTemplateAction";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  review: vi.fn(),
  capabilities: new Set<string>(),
}));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  reviewAppTemplate: mocks.review,
}));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: (capability: string) => mocks.capabilities.has(capability),
  }),
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: mocks.list,
}));
vi.mock("@/hooks/useIsSystemAdmin", () => ({
  useIsSystemAdmin: () => false,
}));

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.list.mockReset();
  mocks.review.mockReset();
  mocks.capabilities.clear();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function render(selectedId?: string) {
  await act(async () =>
    root.render(
      <PublishAppTemplateAction projectId="p1" selectedId={selectedId} />,
    ),
  );
}

function control(): HTMLElement | null {
  return host.querySelector('[data-testid="publish-app-template"]');
}

describe("PublishAppTemplateAction", () => {
  it("shows nothing and reads nothing without settings access", async () => {
    await render();
    expect(mocks.list).not.toHaveBeenCalled();
    expect(host.textContent).toBe("");
    expect(control()).toBeNull();
  });

  it("offers publishing when the project is not published yet", async () => {
    mocks.capabilities.add("project.settings.write");
    await render();
    expect(control()?.getAttribute("aria-label")).toBe(
      "Publish as app template",
    );
  });

  it("reviews the selected Library app when publishing opens", async () => {
    mocks.capabilities.add("project.settings.write");
    mocks.list.mockResolvedValue([
      { id: "a1", name: "Sales" },
      { id: "a2", name: "Support" },
    ]);
    mocks.review.mockRejectedValue(new Error("Example review failure"));
    await render("a2");
    await act(async () => control()?.click());
    expect(document.querySelector("select")?.value).toBe("a2");
    expect(mocks.review).toHaveBeenCalledWith(
      "p1",
      "a2",
      undefined,
      expect.any(AbortSignal),
    );
    expect(document.querySelector('[role="alert"]')?.textContent).toContain(
      "Example review failure",
    );
  });
});
