// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AppTemplateInstallSummary } from "./api";
import {
  AppTemplateUpdateControl,
  InstalledAppsSection,
} from "./InstalledApps";

const mocks = vi.hoisted(() => ({ listAppTemplateInstalls: vi.fn() }));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  listAppTemplateInstalls: mocks.listAppTemplateInstalls,
}));
vi.mock("./UpdateAppTemplateDialog", () => ({
  UpdateAppTemplateDialog: ({
    install,
    onUpdated,
  }: {
    install: AppTemplateInstallSummary;
    onUpdated: () => void;
  }) => (
    <div data-testid="update-dialog">
      {install.app_name}
      <button type="button" onClick={onUpdated}>
        Finish update
      </button>
    </div>
  ),
}));

function install(
  overrides: Partial<AppTemplateInstallSummary>,
): AppTemplateInstallSummary {
  return {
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
    ...overrides,
  };
}

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.listAppTemplateInstalls.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("InstalledAppsSection", () => {
  it("shows each install's state and opens the update for one with an update", async () => {
    mocks.listAppTemplateInstalls.mockResolvedValue([
      install({}),
      install({
        id: "i2",
        app_workspace_id: "app-2",
        app_name: "Board two",
        latest_version: 1,
        update_available: false,
      }),
      install({
        id: "i3",
        app_workspace_id: "app-3",
        app_name: "Old board",
        template_status: "unpublished",
        latest_version: null,
        update_available: false,
      }),
    ]);
    await act(async () => root.render(<InstalledAppsSection projectId="p1" />));
    await flush();
    const text = document.body.textContent ?? "";
    expect(text).toContain("From Pipeline CRM, version 1");
    expect(text).toContain("Up to date");
    expect(text).toContain("No longer published");
    const update = document.querySelector<HTMLButtonElement>(
      '[data-testid="update-app-app-1"]',
    )!;
    expect(update.textContent).toBe("Update to version 2");
    await act(async () => update.click());
    await flush();
    expect(
      document.querySelector('[data-testid="update-dialog"]')?.textContent,
    ).toContain("Deal board");
  });

  it("keeps the walkthrough open while the list reloads after the update", async () => {
    mocks.listAppTemplateInstalls.mockResolvedValueOnce([install({})]);
    await act(async () => root.render(<InstalledAppsSection projectId="p1" />));
    await flush();
    await act(async () =>
      document
        .querySelector<HTMLButtonElement>('[data-testid="update-app-app-1"]')!
        .click(),
    );
    await flush();
    // The reload never settles here: the list is loading the whole time.
    mocks.listAppTemplateInstalls.mockReturnValue(new Promise(() => {}));
    const finish = [...document.querySelectorAll("button")].find(
      (button) => button.textContent === "Finish update",
    )!;
    await act(async () => finish.click());
    await flush();
    expect(document.querySelector('[data-testid="installed-apps"]')).toBeNull();
    expect(
      document.querySelector('[data-testid="update-dialog"]')?.textContent,
    ).toContain("Deal board");
  });

  it("renders nothing when the project has no installs", async () => {
    mocks.listAppTemplateInstalls.mockResolvedValue([]);
    await act(async () => root.render(<InstalledAppsSection projectId="p1" />));
    await flush();
    expect(document.querySelector('[data-testid="installed-apps"]')).toBeNull();
  });
});

describe("AppTemplateUpdateControl", () => {
  it("appears only for the app whose template has an update", async () => {
    const installs = [
      install({ app_workspace_id: "app-1", update_available: false }),
      install({ id: "i2", app_workspace_id: "app-2" }),
    ];
    mocks.listAppTemplateInstalls.mockImplementation(
      async (_projectId: string, appWorkspaceId: string | null) =>
        installs.filter((item) => item.app_workspace_id === appWorkspaceId),
    );
    await act(async () =>
      root.render(
        <AppTemplateUpdateControl
          projectId="p1"
          workspaceId="app-1"
          onUpdated={vi.fn()}
        />,
      ),
    );
    await flush();
    expect(
      document.querySelector('[data-testid="app-template-update-available"]'),
    ).toBeNull();
    await act(async () =>
      root.render(
        <AppTemplateUpdateControl
          projectId="p1"
          workspaceId="app-2"
          onUpdated={vi.fn()}
        />,
      ),
    );
    await flush();
    expect(
      document.querySelector('[data-testid="app-template-update-available"]')
        ?.textContent,
    ).toBe("Update available");
    // The toolbar asks only for its own app's install.
    expect(mocks.listAppTemplateInstalls).toHaveBeenLastCalledWith(
      "p1",
      "app-2",
      expect.any(AbortSignal),
    );
  });
});
