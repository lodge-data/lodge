// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/response";

import type { AppTemplate, AppTemplateInstallReport } from "./api";
import { InstallAppTemplateDialog } from "./InstallAppTemplateDialog";

const mocks = vi.hoisted(() => ({
  listAppTemplates: vi.fn(),
  installAppTemplate: vi.fn(),
  listEntityTypes: vi.fn(),
  listRelationshipTypesDetailed: vi.fn(),
  openWorkspaceInNewChat: vi.fn(),
  navigate: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  listAppTemplates: mocks.listAppTemplates,
  installAppTemplate: mocks.installAppTemplate,
}));
vi.mock("@/modules/ontology-studio/schemaApi", () => ({
  listEntityTypes: mocks.listEntityTypes,
  listRelationshipTypesDetailed: mocks.listRelationshipTypesDetailed,
}));
vi.mock("@/modules/publishing/conversationOpenApi", () => ({
  openWorkspaceInNewChat: mocks.openWorkspaceInNewChat,
}));
vi.mock("react-router-dom", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-router-dom")>()),
  useNavigate: () => mocks.navigate,
}));

const template: AppTemplate = {
  id: "t1",
  project_id: "tp",
  name: "Pipeline CRM",
  description: "Deals and the touches that move them",
  visibility: "everyone",
  category: null,
  organization_name: "Acme",
  published_at: "2026-11-01T00:00:00Z",
  version: 1,
  entity_types: [
    {
      name: "deal",
      display_name: "Deal",
      description: null,
      stratum: "operational",
      states: ["open", "won", "lost", "stalled", "paused"],
      properties: [],
      suggestion: "builder_candidate",
    },
    {
      name: "touch",
      display_name: "Touch",
      description: null,
      stratum: "operational",
      states: [],
      properties: ["channel"],
      suggestion: null,
    },
    {
      name: "person",
      display_name: "Person",
      description: null,
      stratum: "world",
      states: [],
      properties: ["name"],
      suggestion: null,
    },
  ],
  contents: {
    operation_types: ["Log touch"],
    rules: [],
    pipelines: [],
    agent_tasks: [],
    functions: [],
    connectors: [],
  },
  screenshots: [],
  relationship_types: [
    {
      name: "deal_touch",
      display_name: "Deal touch",
      description: null,
      from_entity_type: "deal",
      to_entity_type: "touch",
      suggestion: null,
    },
  ],
};

const entityTypes = [
  {
    name: "builder_candidate",
    display_name: "Candidate",
    stratum: "operational",
    deprecated_at: null,
  },
  {
    name: "contact",
    display_name: "Contact",
    stratum: "world",
    deprecated_at: null,
  },
];

const fitPrompt = `Fit "Pipeline CRM" to this project & verify it renders.\n${"Missing property next_action on builder_candidate. ".repeat(200)}`;

const report: AppTemplateInstallReport = {
  install_id: "i1",
  app_workspace_id: "app-1",
  created: { operation_types: 2, entity_types: 1, apps: 1 },
  needs_fit: [
    {
      kind: "operation type",
      name: "set_follow_up",
      missing: ["property next_action on builder_candidate"],
      definition: {},
    },
  ],
  fit_prompt: fitPrompt,
};

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.listAppTemplates.mockResolvedValue([template]);
  mocks.listEntityTypes.mockResolvedValue(entityTypes);
  mocks.listRelationshipTypesDetailed.mockResolvedValue([]);
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

function buttonNamed(text: string): HTMLButtonElement {
  const match = [...document.querySelectorAll("button")].find(
    (button) => button.textContent?.trim() === text,
  );
  if (!match) throw new Error(`No button "${text}"`);
  return match;
}

function select(testId: string): HTMLSelectElement {
  return document.querySelector<HTMLSelectElement>(
    `[data-testid="${testId}"]`,
  )!;
}

async function choose(testId: string, value: string) {
  const element = select(testId);
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLSelectElement.prototype,
      "value",
    )!.set!.call(element, value);
    element.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

async function click(element: HTMLElement) {
  await act(async () => {
    element.click();
  });
}

async function renderAndPick(onClose = vi.fn(), onInstalled = vi.fn()) {
  await act(async () =>
    root.render(
      <InstallAppTemplateDialog
        projectId="p1"
        folderId="folder-1"
        onClose={onClose}
        onInstalled={onInstalled}
      />,
    ),
  );
  expect(document.body.textContent).toContain("Pipeline CRM");
  expect(document.body.textContent).toContain("Available across Lodge");
  await click(
    document.querySelector<HTMLElement>('[data-testid="app-template-t1"]')!,
  );
  await click(
    document.querySelector<HTMLElement>('[data-testid="app-template-get"]')!,
  );
}

describe("InstallAppTemplateDialog", () => {
  it("searches the store and filters it by category", async () => {
    mocks.listAppTemplates.mockResolvedValue([
      { ...template, category: "sales" },
      {
        ...template,
        id: "t2",
        name: "Work orders",
        description: "Jobs across shops",
        category: "operations",
        entity_types: [],
        relationship_types: [],
        contents: { ...template.contents, operation_types: [] },
      },
    ]);
    await act(async () =>
      root.render(
        <InstallAppTemplateDialog projectId="p1" onClose={vi.fn()} />,
      ),
    );
    const cards = () =>
      [...document.querySelectorAll('[data-testid^="app-template-t"]')].map(
        (card) => card.getAttribute("data-testid"),
      );
    expect(cards()).toEqual(["app-template-t1", "app-template-t2"]);
    const search = document.querySelector<HTMLInputElement>(
      'input[aria-label="Search apps"]',
    )!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )!.set!.call(search, "shops");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(cards()).toEqual(["app-template-t2"]);
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )!.set!.call(search, "touch");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });
    // Matches what it connects and its actions, not only the card.
    expect(cards()).toEqual(["app-template-t1"]);
    expect(document.body.textContent).toContain("Category");
  });

  it("opens straight onto a template picked in the App store, and back closes it", async () => {
    const onClose = vi.fn();
    await act(async () =>
      root.render(
        <InstallAppTemplateDialog
          projectId="p1"
          initialTemplate={template}
          onClose={onClose}
        />,
      ),
    );
    expect(mocks.listAppTemplates).not.toHaveBeenCalled();
    expect(
      document.querySelector('[data-testid="app-template-detail"]'),
    ).not.toBeNull();
    await click(
      document.querySelector<HTMLElement>(
        'button[aria-label="Back to apps"]',
      )!,
    );
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows an empty catalog plainly", async () => {
    mocks.listAppTemplates.mockResolvedValue([]);
    await act(async () =>
      root.render(
        <InstallAppTemplateDialog projectId="p1" onClose={vi.fn()} />,
      ),
    );
    expect(document.body.textContent).toContain("No app templates yet");
  });

  it("shows a load failure with a retry that reloads", async () => {
    mocks.listAppTemplates.mockRejectedValueOnce(new Error("offline"));
    await act(async () =>
      root.render(
        <InstallAppTemplateDialog projectId="p1" onClose={vi.fn()} />,
      ),
    );
    expect(document.body.textContent).toContain("could not be loaded");
    await click(buttonNamed("Try again"));
    expect(mocks.listAppTemplates).toHaveBeenCalledTimes(2);
    // Retrying the catalog leaves the project's types alone.
    expect(mocks.listEntityTypes).toHaveBeenCalledTimes(1);
    expect(mocks.listEntityTypes).toHaveBeenCalledWith(
      "p1",
      expect.any(AbortSignal),
      { includeOperations: false },
    );
    expect(document.body.textContent).toContain("Pipeline CRM");
  });

  it("opens a listing with screenshots, what it needs and what it adds", async () => {
    mocks.listAppTemplates.mockResolvedValue([
      {
        ...template,
        screenshots: [
          { id: "s1", content_type: "image/png" },
          { id: "s2", content_type: "image/jpeg" },
        ],
      },
    ]);
    await act(async () =>
      root.render(
        <InstallAppTemplateDialog projectId="p1" onClose={vi.fn()} />,
      ),
    );
    const cover = document.querySelector<HTMLImageElement>(
      '[data-testid="app-template-t1"] img',
    )!;
    expect(cover.getAttribute("src")).toBe(
      "/api/app-templates/t1/screenshots/s1?project_id=p1",
    );
    await click(
      document.querySelector<HTMLElement>('[data-testid="app-template-t1"]')!,
    );
    const detail = document.querySelector<HTMLElement>(
      '[data-testid="app-template-detail"]',
    )!;
    expect(detail.textContent).toContain("What you connect");
    expect(detail.textContent).toContain("Deal");
    expect(detail.textContent).toContain("Actions: Log touch");
    expect(detail.textContent).not.toContain("Rules:");
    const main = () => detail.querySelector("img")!.getAttribute("src");
    expect(main()).toContain("/screenshots/s1?");
    await click(
      detail.querySelector<HTMLElement>(
        'button[aria-label="Show screenshot 2"]',
      )!,
    );
    expect(main()).toContain("/screenshots/s2?");
    // The binding form waits for Install.
    expect(document.querySelector('[data-testid="socket-entity-deal"]')).toBe(
      null,
    );
    await click(
      document.querySelector<HTMLElement>('[aria-label="Back to apps"]')!,
    );
    expect(document.querySelector('[data-testid="app-template-detail"]')).toBe(
      null,
    );
    expect(document.querySelector('[data-testid="app-template-t1"]')).not.toBe(
      null,
    );
  });

  it("expands a long status list in place and collapses it again", async () => {
    await renderAndPick();
    expect(document.body.textContent).toContain(
      "Statuses: open, won, lost, stalled",
    );
    expect(document.body.textContent).not.toContain("paused");
    await click(buttonNamed("+1 more"));
    expect(document.body.textContent).toContain(
      "Statuses: open, won, lost, stalled, paused",
    );
    expect(buttonNamed("Show fewer").getAttribute("aria-expanded")).toBe(
      "true",
    );
    await click(buttonNamed("Show fewer"));
    expect(document.body.textContent).not.toContain("paused");
  });

  it("prefills suggestions, offers only compatible types, and waits for every answer", async () => {
    await renderAndPick();
    expect(select("socket-entity-deal").value).toBe("bind:builder_candidate");
    const dealOptions = [...select("socket-entity-deal").options]
      .filter((option) => option.value.startsWith("bind:"))
      .map((option) => option.value);
    expect(dealOptions).toEqual(["bind:builder_candidate"]);
    const personOptions = [...select("socket-entity-person").options]
      .filter((option) => option.value.startsWith("bind:"))
      .map((option) => option.value);
    expect(personOptions).toEqual(["bind:contact"]);
    // The link waits for its ends.
    expect(select("socket-link-deal_touch").disabled).toBe(true);
    expect(document.body.textContent).toContain("Answer Touch first");
    expect(buttonNamed("Install").disabled).toBe(true);
    expect(document.body.textContent).toContain("3 left to answer");
    // Plain language only.
    expect(document.body.textContent).not.toMatch(/socket|stratum|entity/i);

    await choose("socket-entity-touch", "add");
    await choose("socket-entity-person", "skip");
    expect(buttonNamed("Install").disabled).toBe(true);
    await choose("socket-link-deal_touch", "add");
    expect(buttonNamed("Install").disabled).toBe(false);
  });

  it("keeps the form and shows the refusal in place when install fails", async () => {
    await renderAndPick();
    await choose("socket-entity-touch", "add");
    await choose("socket-entity-person", "skip");
    await choose("socket-link-deal_touch", "add");
    mocks.installAppTemplate.mockRejectedValueOnce(
      new ApiRequestError({
        message: "Request failed",
        status: 400,
        detail: "Add touch: this project already has a type named touch",
      } as never),
    );
    await click(buttonNamed("Install"));
    expect(document.body.textContent).toContain(
      "Add touch: this project already has a type named touch",
    );
    expect(select("socket-entity-touch").value).toBe("add");
    expect(select("socket-entity-person").value).toBe("skip");
  });

  it("installs, reports, and opens the app's chat with the full fit prompt", async () => {
    const onClose = vi.fn();
    const onInstalled = vi.fn();
    await renderAndPick(onClose, onInstalled);
    await choose("socket-entity-touch", "add");
    await choose("socket-entity-person", "skip");
    await choose("socket-link-deal_touch", "add");
    mocks.installAppTemplate.mockResolvedValueOnce(report);
    await click(buttonNamed("Install"));

    expect(mocks.installAppTemplate).toHaveBeenCalledWith(
      "p1",
      "t1",
      {
        entity_types: {
          deal: { bind: "builder_candidate" },
          touch: { add: true },
          person: { skip: true },
        },
        relationship_types: { deal_touch: { add: true } },
      },
      "folder-1",
    );
    expect(onInstalled).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain("2 actions");
    expect(document.body.textContent).toContain("set_follow_up");
    expect(document.body.textContent).toContain(
      "Missing property next_action on builder_candidate",
    );

    mocks.openWorkspaceInNewChat.mockResolvedValueOnce({
      id: "conv-1",
      project_id: "p1",
    });
    await click(buttonNamed("Open app and fit it"));
    expect(mocks.openWorkspaceInNewChat).toHaveBeenCalledWith(
      "app",
      "app-1",
      "build",
    );
    expect(onClose).toHaveBeenCalled();
    const target: string = mocks.navigate.mock.calls[0][0];
    expect(target).toBe(
      `/projects/p1/research?conversation=conv-1&agent=closed&q=${encodeURIComponent(fitPrompt)}`,
    );
    expect(new URL(target, "http://lodge.test").searchParams.get("q")).toBe(
      fitPrompt,
    );
  });

  it("still opens the chat with the fit prompt when everything fit", async () => {
    await renderAndPick();
    await choose("socket-entity-touch", "add");
    await choose("socket-entity-person", "skip");
    await choose("socket-link-deal_touch", "add");
    mocks.installAppTemplate.mockResolvedValueOnce({
      ...report,
      needs_fit: [],
      fit_prompt: "Verify the app renders against this project's data.",
    });
    await click(buttonNamed("Install"));
    expect(document.body.textContent).toContain("Everything fit this project");
    mocks.openWorkspaceInNewChat.mockResolvedValueOnce({
      id: "conv-2",
      project_id: "p1",
    });
    await click(buttonNamed("Open app and fit it"));
    expect(mocks.navigate).toHaveBeenCalledWith(
      `/projects/p1/research?conversation=conv-2&agent=closed&q=${encodeURIComponent("Verify the app renders against this project's data.")}`,
      {
        state: {
          sendPrompt: "Verify the app renders against this project's data.",
        },
      },
    );
  });
});
