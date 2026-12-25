// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OperationsRuntimeView } from "./OperationsRuntimeView";
import type { OperationsRuntime, RuntimeObject } from "./types";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn(), onOpenModel: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: mocks.apiFetch }));
vi.mock("./OperationsLifecycleGraph", () => ({
  OperationsLifecycleGraph: ({
    onFocus,
  }: {
    onFocus: (focus: { kind: "state"; name: string }) => void;
  }) => (
    <button onClick={() => onFocus({ kind: "state", name: "backlog" })}>
      Focus Backlog
    </button>
  ),
}));
vi.mock("./ObjectLifecycleSection", () => ({
  ObjectLifecycleSection: () => <div>Lifecycle history</div>,
}));

const object: RuntimeObject = {
  id: "22222222-2222-4222-8222-222222222222",
  entity_type: "task",
  entity_type_display_name: "Task",
  canonical_name: "Review supplier proposal",
  state: "backlog",
  state_display_name: "Backlog",
  state_visibility: "accessible",
  state_context: {},
  properties: { owner: "Alex", description: "Compare the supplier proposals." },
  policy: null,
  created_at: "2026-10-20T12:00:00Z",
  updated_at: "2026-10-20T12:00:00Z",
  open_operation_count: 0,
  pending_approval_count: 0,
  latest_operation: null,
  related_entities: [],
  related_entities_truncated: false,
};
const runtime: OperationsRuntime = {
  object_types: [
    {
      name: "task",
      display_name: "Task",
      icon: null,
      states: [{ name: "backlog", display_name: "Backlog", terminal: false }],
      loaded_count: 1,
      open_operation_count: 0,
      pending_approval_count: 0,
    },
  ],
  objects: [object],
  truncated: false,
};
let root: Root;
let host: HTMLDivElement;
let revision: number;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  mocks.apiFetch.mockImplementation(async (path: string) => {
    if (path.includes("/runtime?"))
      return {
        ...runtime,
        object_types: runtime.object_types.map((type) => ({
          ...type,
          states: type.states.map((state) => ({ ...state })),
        })),
        objects: [
          { ...object, properties: { ...object.properties, revision } },
        ],
      };
    if (path.endsWith("/model"))
      return { objects: [], world_types: [], actions: [], edges: [] };
    if (path.startsWith("/ontology/operation-runs?")) return [];
    throw new Error(`Unexpected request: ${path}`);
  });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  revision = 0;
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});
async function render(refreshKey = 0) {
  revision = refreshKey;
  await act(async () =>
    root.render(
      <OperationsRuntimeView
        workspaceId="33333333-3333-4333-8333-333333333333"
        projectId="11111111-1111-4111-8111-111111111111"
        refreshKey={refreshKey}
        onOpenModel={mocks.onOpenModel}
      />,
    ),
  );
}
function dialog() {
  return document.body.querySelector<HTMLElement>('[role="dialog"]');
}
function button(label: string) {
  return [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(
    (el) => el.getAttribute("aria-label") === label || el.textContent === label,
  )!;
}
async function openCard() {
  await act(async () => button("Board").click());
  const trigger = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (el) => el.textContent?.includes(object.canonical_name!),
  )!;
  expect(trigger).toBeDefined();
  await act(async () => {
    trigger.focus();
    trigger.click();
  });
  return trigger;
}

describe("Operate object detail modal", () => {
  it("renders an unavailable state without treating it as the initial state", async () => {
    mocks.apiFetch.mockImplementation(async (path: string) => {
      if (path.includes("/runtime?"))
        return {
          ...runtime,
          objects: [
            {
              ...object,
              state: null,
              state_display_name: "Unavailable",
              state_visibility: "withheld",
              state_context: {},
            },
          ],
        };
      if (path.endsWith("/model"))
        return { objects: [], world_types: [], actions: [], edges: [] };
      if (path.startsWith("/ontology/operation-runs?")) return [];
      throw new Error(`Unexpected request: ${path}`);
    });
    await render();
    await act(async () => button("Table").click());
    const row = host.querySelector<HTMLTableRowElement>("tbody tr")!;
    expect(row.textContent).toContain("Unavailable");
    expect(row.textContent).not.toContain("Backlog");
    await act(async () =>
      row.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
      ),
    );
    expect(dialog()?.textContent).toContain("Unavailable");
  });

  it("opens above the mounted board, preserves detail on refresh, and stays dismissed after another refresh", async () => {
    await render();
    expect(dialog()).toBeNull();
    const trigger = await openCard();
    const detail = dialog()!;
    expect(detail).not.toBeNull();
    expect(host.contains(detail)).toBe(false);
    expect(detail.getAttribute("aria-modal")).toBe("true");
    expect(detail.textContent).toContain(object.canonical_name);
    expect(detail.textContent).toContain("Lifecycle history");
    expect(detail.textContent).toContain("Compare the supplier proposals.");
    expect(host.contains(trigger)).toBe(true);
    expect(host.querySelector("[inert]")).toBeNull();
    await render(1);
    expect(dialog()).toBe(detail);
    expect(detail.textContent).toContain("Revision1");
    await act(async () =>
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      ),
    );
    expect(dialog()).toBeNull();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(document.activeElement).toBe(trigger);
    await render(2);
    expect(dialog()).toBeNull();
  });

  it("opens table rows with Enter or Space and returns focus after closing", async () => {
    await render();
    await act(async () => button("Table").click());
    const row = host.querySelector<HTMLTableRowElement>("tbody tr")!;
    expect(row.tabIndex).toBe(0);
    for (const key of ["Enter", " "]) {
      await act(async () => {
        row.focus();
        row.dispatchEvent(
          new KeyboardEvent("keydown", {
            key,
            bubbles: true,
            cancelable: true,
          }),
        );
      });
      expect(dialog()?.textContent).toContain(object.canonical_name);
      await act(async () => button("Close").click());
      await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
      expect(dialog()).toBeNull();
      expect(document.activeElement).toBe(row);
    }
  });

  it("keeps the See blueprint action connected to the selected object's type", async () => {
    await render();
    await openCard();
    const action = [...dialog()!.querySelectorAll<HTMLButtonElement>("button")].find(
      (item) => item.textContent === "See blueprint",
    );
    expect(action).toBeDefined();
    await act(async () => action!.click());
    expect(mocks.onOpenModel).toHaveBeenCalledWith("task");
    expect(
      mocks.apiFetch.mock.calls.every(
        ([, init]) => !init?.method || init.method === "GET",
      ),
    ).toBe(true);
  });
});

it("keeps a loading skeleton until runtime data arrives without flashing a missing-type action", async () => {
  let resolveRuntime!: (value: OperationsRuntime) => void;
  mocks.apiFetch.mockImplementation((path: string) => {
    if (path.includes("/runtime?"))
      return new Promise<OperationsRuntime>((resolve) => {
        resolveRuntime = resolve;
      });
    if (path.endsWith("/model"))
      return Promise.resolve({
        objects: [],
        world_types: [],
        actions: [],
        edges: [],
      });
    throw new Error(`Unexpected request: ${path}`);
  });
  await render();
  expect(
    host.querySelector('[role="status"][aria-label="Loading…"]'),
  ).not.toBeNull();
  expect(button("Create a kind")).toBeUndefined();
  expect(button("New work item").disabled).toBe(true);
  await act(async () => resolveRuntime(runtime));
  expect(
    host.querySelector('[role="status"][aria-label="Loading…"]'),
  ).toBeNull();
  expect(button("Board").getAttribute("aria-pressed")).toBe("true");
});

it("opens on the board with the lifecycle graph hidden until asked for", async () => {
  await render();
  expect(button("Board").getAttribute("aria-pressed")).toBe("true");
  expect(button("Focus Backlog")).toBeUndefined();
  expect(button("Show lifecycle graph").getAttribute("aria-pressed")).toBe("false");
  await act(async () => button("Show lifecycle graph").click());
  expect(button("Focus Backlog")).toBeDefined();
});

it("preserves a lifecycle state focus when a same-type runtime refresh returns fresh metadata", async () => {
  await render();
  await act(async () => button("Show lifecycle graph").click());
  await act(async () => button("Focus Backlog").click());
  expect(host.textContent).toContain("Focused on state:");
  expect(button("Clear")).toBeDefined();
  await render(1);
  expect(host.textContent).toContain("Focused on state:");
  expect(button("Clear")).toBeDefined();
});
