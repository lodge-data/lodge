// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/response";

import type {
  AppTemplateInstallSummary,
  AppTemplateUpdatePreview,
  AppTemplateUpdateResult,
} from "./api";
import { UpdateAppTemplateDialog } from "./UpdateAppTemplateDialog";

const mocks = vi.hoisted(() => ({
  previewAppTemplateUpdate: vi.fn(),
  applyAppTemplateUpdate: vi.fn(),
  listEntityTypes: vi.fn(),
  listRelationshipTypesDetailed: vi.fn(),
  openWorkspaceInNewChat: vi.fn(),
  navigate: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  previewAppTemplateUpdate: mocks.previewAppTemplateUpdate,
  applyAppTemplateUpdate: mocks.applyAppTemplateUpdate,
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

const install: AppTemplateInstallSummary = {
  id: "i1",
  app_workspace_id: "app-1",
  app_name: "Deal board",
  template_id: "t1",
  template_name: "Pipeline CRM",
  template_status: "available",
  version: 1,
  latest_version: 2,
  update_available: true,
  installed_at: "2026-11-01T00:00:00Z",
  last_updated_at: null,
};

const conflictText =
  "<<<<<<< yours\nmine\n=======\ntheirs\n>>>>>>> template v2\n";

const preview: AppTemplateUpdatePreview = {
  install_id: "i1",
  template_id: "t1",
  template_name: "Pipeline CRM",
  app_workspace_id: "app-1",
  app_name: "Deal board",
  from_version: 1,
  to_version: 2,
  app_revision: 4,
  new_sockets: { entity_types: [], relationship_types: [] },
  unanswered: [],
  type_changes: [
    {
      kind: "entity type",
      socket: "deal",
      target: "builder_candidate",
      summary: "Adds property stage to builder_candidate.",
      action: "apply",
    },
  ],
  definitions: [
    {
      kind: "operation type",
      source_id: "op-new",
      name: "close_deal",
      action: "install",
      summary: "Adds operation type close_deal.",
      missing: [],
      yours: null,
      template: null,
      installed_id: null,
    },
  ],
  files: [
    {
      path: "src/main.tsx",
      status: "conflict",
      conflict: "both_changed",
      base: "a\n",
      ours: "mine\n",
      theirs: "theirs\n",
      result: conflictText,
    },
    {
      path: "src/ids.ts",
      status: "updated",
      conflict: null,
      base: "x\n",
      ours: "x\n",
      theirs: "y\n",
      result: "y\n",
    },
  ],
  dependencies: [],
  source_directories: ["src"],
  conflicts: 1,
  digest: "d".repeat(64),
};

const result: AppTemplateUpdateResult = {
  from_version: 1,
  to_version: 2,
  updated_at: "2026-11-27T00:00:00Z",
  app_revision: 5,
  files: { "src/main.tsx": "resolved", "src/ids.ts": "updated" },
  type_changes: preview.type_changes,
  installed: [{ kind: "operation type", name: "close_deal" }],
  updated: [],
  kept: [],
  needs_fit: [],
  review: [],
  fit_prompt: null,
};

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.previewAppTemplateUpdate.mockResolvedValue(preview);
  mocks.listEntityTypes.mockResolvedValue([]);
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

async function click(element: HTMLElement) {
  await act(async () => {
    element.click();
  });
}

async function typeInto(element: HTMLTextAreaElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLTextAreaElement.prototype,
      "value",
    )!.set!.call(element, value);
    element.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function render(onUpdated = vi.fn()) {
  await act(async () =>
    root.render(
      <UpdateAppTemplateDialog
        projectId="p1"
        install={install}
        onClose={vi.fn()}
        onUpdated={onUpdated}
      />,
    ),
  );
}

describe("UpdateAppTemplateDialog", () => {
  it("lists every change and holds Update until each conflict is resolved", async () => {
    const onUpdated = vi.fn();
    mocks.applyAppTemplateUpdate.mockResolvedValue(result);
    await render(onUpdated);

    expect(mocks.previewAppTemplateUpdate).toHaveBeenCalledWith(
      "p1",
      "i1",
      { to_version: 2, entity_types: {}, relationship_types: {} },
      expect.any(AbortSignal),
    );
    const text = document.body.textContent ?? "";
    expect(text).toContain("Adds property stage to builder_candidate.");
    expect(text).toContain("close_deal");
    expect(text).toContain("src/ids.ts");
    expect(text).toContain("1 conflict to resolve");
    const apply = document.querySelector<HTMLButtonElement>(
      '[data-testid="update-app-template-apply"]',
    )!;
    expect(apply.disabled).toBe(true);

    const editor = document.querySelector<HTMLTextAreaElement>(
      'textarea[aria-label="Resolved text of src/main.tsx"]',
    )!;
    expect(editor.value).toBe(conflictText);
    // Editing the text but leaving a marker keeps the conflict open.
    await typeInto(editor, "<<<<<<< yours\nboth\n");
    expect(apply.disabled).toBe(true);
    await typeInto(editor, "both\n");
    expect(apply.disabled).toBe(false);

    await click(apply);
    expect(mocks.applyAppTemplateUpdate).toHaveBeenCalledWith("p1", "i1", {
      to_version: 2,
      entity_types: {},
      relationship_types: {},
      digest: "d".repeat(64),
      files: { "src/main.tsx": { content: "both\n" } },
      dependencies: {},
      definitions: {},
    });
    expect(onUpdated).toHaveBeenCalledOnce();
    expect(
      document.querySelector('[data-testid="update-report"]'),
    ).not.toBeNull();
    expect(document.body.textContent).toContain("2 app files");
    expect(buttonNamed("Done")).toBeTruthy();
  });

  it("takes a whole side with one click", async () => {
    mocks.applyAppTemplateUpdate.mockResolvedValue(result);
    await render();
    await click(buttonNamed("Take version 2"));
    await click(
      document.querySelector<HTMLButtonElement>(
        '[data-testid="update-app-template-apply"]',
      )!,
    );
    expect(mocks.applyAppTemplateUpdate.mock.calls[0][2].files).toEqual({
      "src/main.tsx": { content: "theirs\n" },
    });
  });

  it("offers a fresh review when the update was refused as stale", async () => {
    mocks.applyAppTemplateUpdate.mockRejectedValue(
      new ApiRequestError({
        message: "Request failed",
        status: 409,
        detail:
          "The app, your types or the template changed since you reviewed this update. Review it again.",
      } as never),
    );
    await render();
    await click(buttonNamed("Keep yours"));
    await click(
      document.querySelector<HTMLButtonElement>(
        '[data-testid="update-app-template-apply"]',
      )!,
    );
    expect(document.body.textContent).toContain("Review it again.");
    await click(buttonNamed("Review again"));
    expect(mocks.previewAppTemplateUpdate).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("1 conflict to resolve");
  });

  it("asks for new record types before the review", async () => {
    mocks.previewAppTemplateUpdate.mockResolvedValueOnce({
      ...preview,
      files: [],
      conflicts: 0,
      unanswered: ["company"],
      new_sockets: {
        entity_types: [
          {
            name: "company",
            display_name: "Company",
            description: null,
            stratum: "world",
            states: [],
            properties: ["domain"],
            suggestion: null,
          },
        ],
        relationship_types: [],
      },
    });
    await render();
    expect(document.body.textContent).toContain("Company");
    expect(buttonNamed("Continue").disabled).toBe(true);
    const company = document.querySelector<HTMLSelectElement>(
      '[data-testid="socket-entity-company"]',
    )!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        HTMLSelectElement.prototype,
        "value",
      )!.set!.call(company, "add");
      company.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await click(buttonNamed("Continue"));
    expect(mocks.previewAppTemplateUpdate).toHaveBeenLastCalledWith(
      "p1",
      "i1",
      {
        to_version: 2,
        entity_types: { company: { add: true } },
        relationship_types: {},
      },
      expect.any(AbortSignal),
    );
  });
});
