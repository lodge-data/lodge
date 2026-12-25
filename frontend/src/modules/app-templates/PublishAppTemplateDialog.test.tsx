// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { visibilityAllowed, type AppTemplatePublication } from "./api";
import { PublishAppTemplateDialog } from "./PublishAppTemplateDialog";

const mocks = vi.hoisted(() => ({
  publishAppTemplate: vi.fn(),
  unpublishAppTemplate: vi.fn(),
  confirm: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  publishAppTemplate: mocks.publishAppTemplate,
  unpublishAppTemplate: mocks.unpublishAppTemplate,
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => mocks.confirm,
}));

const publication: AppTemplatePublication = {
  id: "row",
  project_id: "p1",
  name: "Pipeline CRM",
  description: "Deals",
  visibility: "organization",
  category: "sales",
  published_at: "2026-11-01T00:00:00Z",
  version: 1,
};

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

function radio(value: string): HTMLInputElement {
  return document.querySelector<HTMLInputElement>(
    `input[name="app-template-visibility"][value="${value}"]`,
  )!;
}

function buttonNamed(text: string): HTMLButtonElement {
  const match = [...document.querySelectorAll("button")].find(
    (button) => button.textContent?.trim() === text,
  );
  if (!match) throw new Error(`No button "${text}"`);
  return match;
}

async function renderDialog(props: {
  isSystemAdmin: boolean;
  publication?: typeof publication | null;
  onChanged?: () => void;
}) {
  await act(async () =>
    root.render(
      <PublishAppTemplateDialog
        projectId="p1"
        appName="Builder pipeline"
        appId="app1"
        review={{
          items: [],
          additional: [],
          problems: [],
          digest: "digest",
          publication: props.publication ?? null,
        }}
        publication={props.publication ?? null}
        isSystemAdmin={props.isSystemAdmin}
        onClose={vi.fn()}
        onChanged={props.onChanged ?? vi.fn()}
      />,
    ),
  );
}

describe("PublishAppTemplateDialog", () => {
  it("allows Everyone only for system administrators", () => {
    expect(visibilityAllowed("organization", false)).toBe(true);
    expect(visibilityAllowed("everyone", false)).toBe(false);
    expect(visibilityAllowed("everyone", true)).toBe(true);
  });

  it("disables Everyone for a project manager who is not a system administrator", async () => {
    await renderDialog({ isSystemAdmin: false });
    expect(radio("organization").checked).toBe(true);
    expect(radio("everyone").disabled).toBe(true);
    expect(document.body.textContent).toContain(
      "Only a system administrator can publish to everyone.",
    );
  });

  it("lets a system administrator publish to everyone", async () => {
    const onChanged = vi.fn();
    mocks.publishAppTemplate.mockResolvedValueOnce({
      ...publication,
      visibility: "everyone",
    });
    await renderDialog({ isSystemAdmin: true, onChanged });
    expect(radio("everyone").disabled).toBe(false);
    await act(async () => radio("everyone").click());
    await act(async () =>
      document
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!
        .click(),
    );
    await act(async () => buttonNamed("Publish").click());
    expect(mocks.publishAppTemplate).toHaveBeenCalledWith("p1", {
      name: "Builder pipeline",
      app_id: "app1",
      additional: [],
      reviewed_snapshot: "digest",
      description: null,
      visibility: "everyone",
      category: null,
    });
    expect(onChanged).toHaveBeenCalledWith(
      expect.objectContaining({ visibility: "everyone" }),
    );
  });

  it("keeps a published template's category and sends the one chosen", async () => {
    mocks.publishAppTemplate.mockResolvedValueOnce(publication);
    await renderDialog({ isSystemAdmin: false, publication });
    const select = document.querySelector<HTMLSelectElement>(
      '[data-testid="app-template-category"]',
    )!;
    expect(select.value).toBe("sales");
    await act(async () => {
      select.value = "operations";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () =>
      document
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!
        .click(),
    );
    await act(async () => buttonNamed("Publish update").click());
    expect(mocks.publishAppTemplate).toHaveBeenCalledWith(
      "p1",
      expect.objectContaining({ category: "operations" }),
    );
  });

  it("unpublishes a published template after confirmation", async () => {
    const onChanged = vi.fn();
    mocks.confirm.mockResolvedValueOnce(true);
    mocks.unpublishAppTemplate.mockResolvedValueOnce(undefined);
    await renderDialog({ isSystemAdmin: false, publication, onChanged });
    expect(buttonNamed("Publish update")).toBeDefined();
    expect(document.body.textContent).toContain("when you publish an update");
    await act(async () => buttonNamed("Unpublish template").click());
    expect(mocks.unpublishAppTemplate).toHaveBeenCalledWith("p1", "app1");
    expect(onChanged).toHaveBeenCalledWith(null);
  });
});
