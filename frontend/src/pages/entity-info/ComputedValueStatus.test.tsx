// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ComputedValueNotice } from "./ComputedValueStatus";
import type { ComputedValue } from "./computedValuesModel";

const state = vi.hoisted(() => ({
  calls: [] as Array<{ path: string; method?: string; body?: unknown }>,
  pipelineStarts: [] as Array<{ definitionId: string; payload: unknown }>,
  error: null as unknown,
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: async (path: string, init?: RequestInit) => {
    state.calls.push({
      path,
      method: init?.method,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    if (state.error) throw state.error;
    return { id: "run-2", status: "succeeded" };
  },
}));
vi.mock("@/modules/pipelines/managedPipelineRunsApi", () => ({
  startManagedPipelineRun: async (definitionId: string, payload: unknown) => {
    state.pipelineStarts.push({ definitionId, payload });
    return { id: "pipeline-run" };
  },
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  state.calls = [];
  state.pipelineStarts = [];
  state.error = null;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

function stale(overrides: Partial<ComputedValue> = {}): ComputedValue {
  return {
    property_name: "boundary_noise",
    computed_at: "2026-07-14T10:00:00+00:00",
    producer: {
      kind: "operation_run",
      run_id: "run-1",
      node_key: null,
      source_kind: "ontology_operation",
      source_id: "run-1",
    },
    inputs_recorded: true,
    input_count: 2,
    stale: true,
    changed_inputs: [
      {
        entity_id: "c11",
        entity_name: "Condition 11",
        entity_type: "permit_condition",
        change: "properties_changed",
        properties: ["limit_dba"],
        restricted_property_count: 0,
        changed_at: "2026-08-02T09:00:00+00:00",
      },
    ],
    rerun: {
      kind: "operation_run",
      operation_type_id: "op-1",
      operation_type_name: "model_noise",
      operation_type_label: "Model boundary noise",
      target_entity_id: "study-1",
      parameters: { scenario: "july" },
    },
    ...overrides,
  };
}

function rerunButton(): HTMLButtonElement | null {
  return host.querySelector('[data-testid="computed-value-rerun"]');
}

it("explains why the value is stale and re-runs the operation that produced it", async () => {
  const onRerun = vi.fn();
  await act(async () => root.render(<ComputedValueNotice value={stale()} onRerun={onRerun} />));
  expect(host.textContent).toContain("Computed by Model boundary noise");
  expect(host.textContent).toContain("Stale since Condition 11: Limit dba changed");

  await act(async () => rerunButton()!.click());
  expect(state.calls).toEqual([
    {
      path: "/ontology/operation-runs",
      method: "POST",
      body: {
        operation_type_id: "op-1",
        target_entity_id: "study-1",
        parameters: { scenario: "july" },
        execute: true,
      },
    },
  ]);
  expect(onRerun).toHaveBeenCalledTimes(1);
});

it("starts the pipeline step again and says the value updates when it finishes", async () => {
  const value = stale({
    producer: {
      kind: "pipeline_run",
      run_id: "p-run",
      node_key: "write_score",
      source_kind: "workflow_automation",
      source_id: "def-1",
    },
    rerun: { kind: "pipeline_run", definition_id: "def-1", node_key: "write_score" },
  });
  await act(async () => root.render(<ComputedValueNotice value={value} onRerun={vi.fn()} />));
  await act(async () => rerunButton()!.click());
  expect(state.pipelineStarts).toEqual([
    { definitionId: "def-1", payload: { target_node_keys: ["write_score"] } },
  ]);
  expect(host.textContent).toContain("Pipeline run started.");
  expect(rerunButton()!.disabled).toBe(true);
});

it("reports a failed re-run in place", async () => {
  state.error = new Error("Approval required");
  const onRerun = vi.fn();
  await act(async () => root.render(<ComputedValueNotice value={stale()} onRerun={onRerun} />));
  await act(async () => rerunButton()!.click());
  expect(host.querySelector('[role="alert"]')?.textContent).toBe("Approval required");
  expect(onRerun).not.toHaveBeenCalled();
});

it("offers no re-run for a fresh value or one shown without its parameters", async () => {
  await act(async () =>
    root.render(
      <ComputedValueNotice value={stale({ stale: false, changed_inputs: [] })} onRerun={vi.fn()} />,
    ),
  );
  expect(host.textContent).toContain("Inputs unchanged since then.");
  expect(rerunButton()).toBeNull();

  const publicView = stale();
  if (publicView.rerun?.kind === "operation_run") delete publicView.rerun.parameters;
  await act(async () => root.render(<ComputedValueNotice value={publicView} onRerun={vi.fn()} />));
  expect(rerunButton()).toBeNull();
});
