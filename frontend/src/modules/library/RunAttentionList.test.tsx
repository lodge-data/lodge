// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RunAttentionList } from "./RunAttentionList";
import type {
  AttentionItem,
  AttentionPage,
  RunAttention,
} from "./runAttention";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/lib/i18n", () => ({
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      values ? `${text} ${JSON.stringify(values)}` : text,
    formatRelativeTime: () => "2 days ago",
    formatDateTime: (value: string) => value,
    formatCompactNumber: (value: number) => String(value),
  }),
  defineText: (text: string) => text,
  defineSourceText: (text: string) => text,
}));

function item(values: Partial<AttentionItem>): AttentionItem {
  return {
    source_key: "connection:c1",
    state: "active",
    kind: "connection",
    label: "Drive",
    status: "failed",
    reason: null,
    detail: null,
    occurred_at: "2026-11-10T00:00:00Z",
    source_id: "c1",
    run_id: "r1",
    failed_items: 0,
    error_kind: null,
    needs_reconnect: false,
    finished_with_failures: false,
    ...values,
  };
}

function page(items: AttentionItem[], canDismiss = true): AttentionPage {
  return { items, can_dismiss: canDismiss, stale_after_days: 7 };
}

const host = document.createElement("div");
const root = createRoot(host);
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockResolvedValue({ changed: 1 });
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

async function render(data: AttentionPage, reload = () => {}) {
  const attention: RunAttention = { data, error: null, reload };
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RunAttentionList projectId="p1" attention={attention} />
      </MemoryRouter>,
    );
  });
}

function button(text: string): HTMLButtonElement | undefined {
  return [...host.querySelectorAll("button")].find((node) =>
    node.textContent?.startsWith(text),
  );
}

function tableItems(count: number): AttentionItem[] {
  return Array.from({ length: count }, (_, index) =>
    item({
      source_key: `projection:t${index}`,
      kind: "projection",
      label: `Table ${index}`,
      status: "blocked",
      reason: "Ontology contract incomplete",
      source_id: `t${index}`,
      run_id: `run-${index}`,
    }),
  );
}

it("collapses identical failures into one row whose count opens every source", async () => {
  await render(page(tableItems(89)));
  const rows = host.querySelectorAll("#run-attention-active-list > li");
  expect(rows).toHaveLength(1);
  expect(host.textContent).toContain("Ontology contract incomplete");
  expect(host.textContent).toContain('{"count":89}');
  expect(host.textContent).not.toContain("Table 88");

  await act(async () => button("Show all")?.click());
  for (let index = 0; index < 89; index += 1)
    expect(host.textContent).toContain(`Table ${index}`);
});

it("shows the server's message as given", async () => {
  const plain = "Lodge doesn't have permission to read this source.";
  await render(page([item({ kind: "pipeline", reason: plain })]));
  expect(host.textContent).toContain(plain);
});

it("names known connector errors in plain words when the server sent none", async () => {
  await render(page([item({ error_kind: "permission_drift" })]));
  expect(host.textContent).toContain(
    "The source stopped letting Lodge read something this connection is set to read.",
  );
});

it("prefers the server's specific reason to the error kind's general line", async () => {
  const reason =
    "Lodge could not read any of the selected Slack channels (C1, C2). Invite the app.";
  await render(
    page([item({ label: "Slack", error_kind: "permission_drift", reason })]),
  );
  expect(host.textContent).toContain(reason);
  expect(host.textContent).not.toContain("stopped letting Lodge read");
  const links = [...host.querySelectorAll("a")].map((node) => node.textContent);
  expect(links).toContain("Open connection");
  expect(links).not.toContain("Reconnect");
});

it("keeps the stored error behind a details toggle", async () => {
  const detail = "Connector sync failed: auth_revoked -- Client error '401'";
  await render(
    page([item({ reason: "KenPom rejected the saved key.", detail })]),
  );
  expect(host.textContent).not.toContain(detail);

  await act(async () => button("Details")?.click());
  expect(host.textContent).toContain(detail);

  await act(async () => button("Hide details")?.click());
  expect(host.textContent).not.toContain(detail);
});

it("puts older and dismissed failures in their own collapsed sections", async () => {
  await render(
    page([
      item({ source_key: "connection:a", label: "Fresh" }),
      item({ source_key: "connection:b", label: "Stale", state: "older" }),
      item({
        source_key: "connection:c",
        label: "Snoozed",
        state: "dismissed",
      }),
    ]),
  );
  expect(host.textContent).toContain("Fresh");
  expect(host.textContent).toContain("Older");
  expect(host.textContent).toContain("Dismissed");
  expect(host.textContent).not.toContain("Stale");
  expect(host.textContent).not.toContain("Snoozed");

  const older = host.querySelector(
    '[aria-controls="run-attention-older-list"]',
  );
  await act(async () => (older as HTMLButtonElement).click());
  expect(host.textContent).toContain("Stale");
});

it("dismisses every visible failure and reloads", async () => {
  const reload = vi.fn();
  await render(page(tableItems(3)), reload);
  const header = host.querySelector("#run-attention-active")?.closest("header");
  const dismissAll = [...(header?.querySelectorAll("button") ?? [])].find(
    (node) => node.textContent === "Dismiss all",
  );
  await act(async () => dismissAll?.click());
  const [path, init] = apiFetch.mock.calls[0];
  expect(path).toBe("/projects/p1/activity/run-health/attention/dismiss");
  expect(JSON.parse(init.body)).toEqual({
    source_keys: ["projection:t0", "projection:t1", "projection:t2"],
  });
  expect(reload).toHaveBeenCalled();
});

it("restores a dismissed failure", async () => {
  await render(page([item({ state: "dismissed" })]));
  const show = host.querySelector(
    '[aria-controls="run-attention-dismissed-list"]',
  );
  await act(async () => (show as HTMLButtonElement).click());
  const restore = [...host.querySelectorAll("li button")].find(
    (node) => node.textContent === "Restore",
  );
  await act(async () => (restore as HTMLButtonElement).click());
  expect(apiFetch.mock.calls[0][0]).toContain("/attention/restore");
});

it("offers no dismiss actions to someone who cannot dismiss", async () => {
  await render(page(tableItems(2), false));
  expect(button("Dismiss")).toBeUndefined();
  expect(button("Show all")).toBeDefined();
});

it("says nothing is failing when the list is empty", async () => {
  await render(page([]));
  expect(host.textContent).toContain("Nothing is failing right now.");
});
