// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AppTemplate } from "@/modules/app-templates/api";

const mocks = vi.hoisted(() => ({
  listAppTemplates: vi.fn(),
  dialog: vi.fn(),
}));

vi.mock("@/modules/app-templates/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/modules/app-templates/api")>()),
  listAppTemplates: mocks.listAppTemplates,
}));
// The walkthrough has its own tests; here it only has to open on the pick.
vi.mock("@/modules/app-templates/InstallAppTemplateDialog", () => ({
  InstallAppTemplateDialog: (props: {
    projectId: string;
    initialTemplate?: AppTemplate;
  }) => {
    mocks.dialog(props);
    return (
      <div data-testid="install-dialog">{props.initialTemplate?.name}</div>
    );
  },
}));

const { ProjectAppStorePage, ProjectStartFromAppPage } = await import(
  "./ProjectAppStorePage"
);

function template(overrides: Partial<AppTemplate>): AppTemplate {
  return {
    id: "t",
    project_id: "tp",
    name: "Template",
    description: null,
    visibility: "organization",
    category: null,
    organization_name: null,
    published_at: "2026-11-01T00:00:00Z",
    version: 1,
    entity_types: [],
    relationship_types: [],
    contents: {
      operation_types: [],
      rules: [],
      pipelines: [],
      agent_tasks: [],
      functions: [],
      connectors: [],
    },
    screenshots: [],
    ...overrides,
  };
}

const crm = template({
  id: "crm",
  name: "Pipeline CRM",
  visibility: "everyone",
  category: "sales",
});
const orders = template({ id: "orders", name: "Work orders" });

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  for (const mock of Object.values(mocks)) mock.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function renderAt(path: string) {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/projects/:projectId/store"
            element={<ProjectAppStorePage />}
          />
          <Route
            path="/projects/:projectId/start"
            element={<ProjectStartFromAppPage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

function cardIds(): (string | null)[] {
  return [...host.querySelectorAll('[data-testid^="app-template-"]')].map(
    (card) => card.getAttribute("data-testid"),
  );
}

function links(): Record<string, string | null> {
  return Object.fromEntries(
    [...host.querySelectorAll("a")].map((link) => [
      link.textContent?.trim() ?? "",
      link.getAttribute("href"),
    ]),
  );
}

describe("ProjectStartFromAppPage", () => {
  it("offers the featured apps first, with the empty project and setup one click away", async () => {
    mocks.listAppTemplates.mockResolvedValue([crm, orders]);
    await renderAt("/projects/p1/start");
    expect(mocks.listAppTemplates).toHaveBeenCalledWith(
      "p1",
      expect.any(AbortSignal),
    );
    expect(host.querySelector("h1")?.textContent).toBe("Start from an app");
    expect(cardIds()).toEqual(["app-template-crm"]);
    expect(links()).toEqual({
      "Browse the App store": "/projects/p1/store",
      "Start from an empty project": "/projects/p1/workspace",
      "Open the setup checklist": "/projects/p1/setup",
    });
  });

  it("opens the install walkthrough on the picked app, installing into this project", async () => {
    mocks.listAppTemplates.mockResolvedValue([crm]);
    await renderAt("/projects/p1/start");
    // Every installable app is featured, so there is no more to browse.
    expect(links()["Browse the App store"]).toBeUndefined();
    await act(async () =>
      host.querySelector<HTMLElement>('[data-testid="app-template-crm"]')!.click(),
    );
    expect(host.querySelector('[data-testid="install-dialog"]')?.textContent).toBe(
      "Pipeline CRM",
    );
    expect(mocks.dialog).toHaveBeenLastCalledWith(
      expect.objectContaining({ projectId: "p1", initialTemplate: crm }),
    );
  });

  it("keeps the empty project and the setup checklist when there are no apps to start from", async () => {
    mocks.listAppTemplates.mockResolvedValue([]);
    await renderAt("/projects/p1/start");
    expect(host.textContent).toContain("No apps to start from yet");
    expect(links()).toEqual({
      "Start from an empty project": "/projects/p1/workspace",
      "Open the setup checklist": "/projects/p1/setup",
    });
  });

  it("shows a load failure with a retry", async () => {
    mocks.listAppTemplates
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce([crm]);
    await renderAt("/projects/p1/start");
    expect(host.textContent).toContain("could not be loaded");
    const retry = [...host.querySelectorAll("button")].find(
      (button) => button.textContent?.trim() === "Try again",
    )!;
    await act(async () => retry.click());
    expect(cardIds()).toEqual(["app-template-crm"]);
  });
});

describe("ProjectAppStorePage", () => {
  it("lists every installable app and opens the picked one's listing", async () => {
    mocks.listAppTemplates.mockResolvedValue([crm, orders]);
    await renderAt("/projects/p1/store");
    expect(cardIds()).toEqual(["app-template-crm", "app-template-orders"]);
    expect(host.querySelector('input[aria-label="Search apps"]')).not.toBeNull();
    await act(async () =>
      host
        .querySelector<HTMLElement>('[data-testid="app-template-orders"]')!
        .click(),
    );
    expect(mocks.dialog).toHaveBeenLastCalledWith(
      expect.objectContaining({ projectId: "p1", initialTemplate: orders }),
    );
  });
});
