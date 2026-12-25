// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RunHealthPanel } from "./RunHealthPanel";
import type { RunAttention } from "./runAttention";

const apiFetch = vi.hoisted(() => vi.fn());
const branch = vi.hoisted(() => ({ id: null as string | null }));
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/modules/branches/ProjectBranchContext", () => ({
  useProjectBranch: () => ({
    activeEnvironment: branch.id ? { id: branch.id } : null,
  }),
}));
vi.mock("@/lib/i18n", () => ({
  useI18n: () => ({
    t: (text: string) => text,
    formatRelativeTime: () => "1 hour ago",
    formatDateTime: (value: string) => value,
    formatCompactNumber: (value: number) => String(value),
  }),
  defineText: (text: string) => text,
  defineSourceText: (text: string) => text,
}));

const quiet: RunAttention = {
  data: { items: [], can_dismiss: false, stale_after_days: 7 },
  error: null,
  reload: () => {},
};

const host = document.createElement("div");
const root = createRoot(host);
beforeEach(() => {
  branch.id = null;
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockImplementation((path: string) => {
    if (path.includes("/connections"))
      return Promise.resolve({
        available: true,
        items: [
          {
            id: "connection-1",
            name: "Drive",
            status: "active",
            last_sync_at: null,
            last_success_at: null,
            consecutive_failures: 0,
            latest_sync_status: "complete",
            latest_sync_failed_items: 2,
          },
        ],
      });
    if (path.includes("/pipelines"))
      return Promise.resolve({
        available: true,
        items: [
          {
            id: "pipeline-1",
            name: "Orders",
            triggers_enabled: false,
            latest_status: "failed",
            latest_run_at: null,
            last_success_at: null,
            next_run_at: null,
          },
        ],
      });
    return Promise.resolve({
      items: [
        {
          id: "run-1",
          kind: "pipeline",
          label: "Orders",
          status: "failed",
          created_at: "2026-01-01T00:00:00Z",
          resource_id: "pipeline-1",
          failed_items: 0,
        },
      ],
      next_cursor: null,
    });
  });
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("shows current states, partial sync failures and run history", async () => {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel projectId="project-1" attention={quiet} />
      </MemoryRouter>,
    );
  });
  expect(host.textContent).toContain("Automatic runs paused");
  expect(host.textContent).toContain("Sync needs attention");
  expect(host.textContent).toContain("Recent runs");
  expect(
    host.querySelector('a[href*="connection=connection-1"]'),
  ).not.toBeNull();
});

it("requests the selected status from the server", async () => {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel projectId="project-1" attention={quiet} />
      </MemoryRouter>,
    );
  });
  const select = host.querySelector(
    'select[aria-label="Run status"]',
  ) as HTMLSelectElement;
  await act(async () => {
    select.value = "attention";
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(
    apiFetch.mock.calls.some(([path]) =>
      String(path).includes("status=attention"),
    ),
  ).toBe(true);
});

it("refreshes current health and reloads when the branch changes", async () => {
  vi.useFakeTimers();
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel projectId="project-1" attention={quiet} />
      </MemoryRouter>,
    );
  });
  const firstCalls = apiFetch.mock.calls.length;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(15_000);
  });
  expect(apiFetch.mock.calls.length).toBeGreaterThan(firstCalls);
  const beforeBranchChange = apiFetch.mock.calls.length;
  branch.id = "branch-1";
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel projectId="project-1" attention={quiet} />
      </MemoryRouter>,
    );
  });
  expect(apiFetch.mock.calls.length).toBeGreaterThan(beforeBranchChange);
});

it("lists failing work first with a link to fix it", async () => {
  const reload = vi.fn();
  const attention: RunAttention = {
    data: {
      items: [
        {
          source_key: "connection:connection-1",
          state: "active",
          kind: "connection",
          label: "Drive",
          status: "error",
          reason: null,
          detail: null,
          occurred_at: "2026-01-01T00:00:00Z",
          source_id: "connection-1",
          run_id: null,
          failed_items: 0,
          error_kind: "auth_revoked",
          needs_reconnect: true,
          finished_with_failures: false,
        },
        {
          source_key: "mapping:mapping-1",
          state: "active",
          kind: "mapping",
          label: "Assets to Equipment",
          status: "failed",
          reason: "Column serial is missing",
          detail: null,
          occurred_at: "2026-01-01T00:00:00Z",
          source_id: "mapping-1",
          run_id: "run-9",
          failed_items: 0,
          error_kind: null,
          needs_reconnect: false,
          finished_with_failures: false,
        },
      ],
      can_dismiss: false,
      stale_after_days: 7,
    },
    error: null,
    reload,
  };
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel projectId="project-1" attention={attention} />
      </MemoryRouter>,
    );
  });
  const text = host.textContent ?? "";
  expect(text.indexOf("Assets to Equipment")).toBeGreaterThan(-1);
  expect(text.indexOf("Drive")).toBeLessThan(text.indexOf("Pipelines"));
  expect(text.indexOf("Column serial is missing")).toBeLessThan(
    text.indexOf("Pipelines"),
  );
  const reconnect = [...host.querySelectorAll("a")].find(
    (link) => link.textContent === "Reconnect",
  );
  expect(reconnect?.getAttribute("href")).toContain("connection=connection-1");
  const mappingRun = [...host.querySelectorAll("a")].find((link) =>
    link.getAttribute("href")?.includes("run_id=run-9"),
  );
  expect(mappingRun?.textContent).toBe("Open run");
  const refresh = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Refresh",
  );
  await act(async () => refresh?.click());
  expect(reload).toHaveBeenCalled();
});

it("shows a placeholder while failing work loads", async () => {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunHealthPanel
          projectId="project-1"
          attention={{ data: null, error: null, reload: () => {} }}
        />
      </MemoryRouter>,
    );
  });
  expect(
    host.querySelector('[aria-label="Loading tasks that need attention"]'),
  ).not.toBeNull();
});
