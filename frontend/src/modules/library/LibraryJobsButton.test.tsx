// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryJobsButton } from "./LibraryJobsButton";

const apiFetch = vi.hoisted(() => vi.fn());
const attention = vi.hoisted(() => ({ count: 0, older: 0 }));
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/modules/branches/ProjectBranchContext", () => ({
  useProjectBranch: () => ({ activeEnvironment: null }),
}));

function failing(count: number, state = "active") {
  return Array.from({ length: count }, (_, index) => ({
    source_key: `connection:${index}`,
    state,
    kind: "connection",
    label: `Drive ${index}`,
    status: "error",
    reason: null,
    detail: null,
    occurred_at: null,
    source_id: `connection-${index}`,
    run_id: null,
    failed_items: 0,
    error_kind: null,
    needs_reconnect: false,
    finished_with_failures: false,
  }));
}

const host = document.createElement("div");
const root = createRoot(host);
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockImplementation((path: string) => {
    if (path.endsWith("/attention"))
      return Promise.resolve({
        items: [
          ...failing(attention.count),
          ...failing(attention.older, "older").map((row) => ({
            ...row,
            source_key: `older:${row.source_key}`,
          })),
        ],
        can_dismiss: true,
        stale_after_days: 7,
      });
    return new Promise(() => {});
  });
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

async function render() {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <LibraryJobsButton
          projectId="project-1"
          onSelect={() => {}}
          canCleanup={false}
        />
      </MemoryRouter>,
    );
  });
}

it("shows a count badge and names the failures when work needs attention", async () => {
  attention.count = 2;
  attention.older = 0;
  await render();
  const button = host.querySelector("button");
  expect(button?.getAttribute("aria-label")).toBe("2 tasks need attention");
  expect(
    host.querySelector('[data-testid="run-attention-badge"]')?.textContent,
  ).toBe("2");
});

it("keeps the plain control when nothing is failing", async () => {
  attention.count = 0;
  attention.older = 0;
  await render();
  expect(host.querySelector("button")?.getAttribute("aria-label")).toBe(
    "Running tasks",
  );
  expect(host.querySelector('[data-testid="run-attention-badge"]')).toBeNull();
});

it("leaves older and dismissed failures out of the badge", async () => {
  attention.count = 1;
  attention.older = 86;
  await render();
  expect(host.querySelector("button")?.getAttribute("aria-label")).toBe(
    "1 task needs attention",
  );
  expect(
    host.querySelector('[data-testid="run-attention-badge"]')?.textContent,
  ).toBe("1");
});

it("uses a compact count for many failures", async () => {
  attention.count = 1200;
  attention.older = 0;
  await render();
  expect(
    host.querySelector('[data-testid="run-attention-badge"]')?.textContent,
  ).toBe("1.2K");
});
