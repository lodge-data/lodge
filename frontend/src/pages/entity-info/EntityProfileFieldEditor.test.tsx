// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/response";
import type { SourceWritebackOutcome } from "@/modules/tabular-ontology/sourceWriteback";
import { EntityProfileFieldEditor } from "./EntityProfileFieldEditor";

const state = vi.hoisted(() => ({
  response: null as unknown,
  error: null as unknown,
  calls: [] as Array<{ path: string; method?: string; body?: unknown }>,
  toasts: { success: [] as string[], error: [] as string[], warning: [] as string[] },
}));
vi.mock("@/api/client", () => ({
  apiFetch: async (path: string, init?: RequestInit) => {
    state.calls.push({
      path,
      method: init?.method,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    if (state.error) throw state.error;
    return state.response;
  },
}));
vi.mock("@/lib/toastBus", () => ({
  showSuccessToast: (message: string) => state.toasts.success.push(message),
  showErrorToast: (message: string) => state.toasts.error.push(message),
  showWarningToast: (message: string) => state.toasts.warning.push(message),
}));

function outcome(patch: Partial<SourceWritebackOutcome>): SourceWritebackOutcome {
  return {
    property: "pipeline_stage",
    mapping_id: "m-1",
    mapping_name: "Recruiting pipeline",
    status: "written",
    message: null,
    locations: ["Site Log / Repairs, cell F12"],
    lodge_value: "Scoped",
    source_value: "Work Scoped",
    read_value: "Watching",
    source_current_values: [],
    writeback_id: null,
    ...patch,
  };
}

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;
const onSaved = vi.fn(async () => undefined);

beforeEach(() => {
  state.response = {};
  state.error = null;
  state.calls = [];
  state.toasts = { success: [], error: [], warning: [] };
  onSaved.mockClear();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function openAndSave() {
  await act(async () =>
    root.render(
      <EntityProfileFieldEditor
        entityId="e-1"
        projectId="p-1"
        field={{ kind: "property", name: "pipeline_stage", value: "Scoped" }}
        onSaved={onSaved}
      />,
    ),
  );
  const trigger = host.querySelector<HTMLButtonElement>(
    'button[aria-label="Edit Pipeline Stage"]',
  );
  if (!trigger) throw new Error("edit trigger not rendered");
  await act(async () => trigger.click());
  const form = document.body.querySelector("form");
  if (!form) throw new Error("edit dialog not open");
  await act(async () => form.requestSubmit());
}

describe("source write-back feedback when an entity value is saved", () => {
  it("confirms quietly where a written value went", async () => {
    state.response = { source_writeback: [outcome({ status: "written" })] };
    await openAndSave();
    expect(state.calls[0]).toMatchObject({
      path: "/ontology/entities/e-1/profile",
      method: "PATCH",
      body: { properties: { pipeline_stage: "Scoped" } },
    });
    expect(onSaved).toHaveBeenCalledOnce();
    expect(state.toasts.success).toEqual([
      "Entity value saved with provenance. Written to Site Log / Repairs, cell F12.",
    ]);
    expect(state.toasts.warning).toEqual([]);
  });

  it("says a value kept in Lodge was not written to its source, and why", async () => {
    state.response = {
      source_writeback: [
        outcome({
          status: "not_written",
          locations: [],
          message: "The connection does not allow edits.",
        }),
      ],
    };
    await openAndSave();
    expect(onSaved).toHaveBeenCalledOnce();
    expect(state.toasts.success).toEqual(["Entity value saved with provenance."]);
    expect(state.toasts.warning).toEqual([
      "pipeline_stage is saved in Lodge but not written to Recruiting pipeline: The connection does not allow edits.",
    ]);
  });

  it("shows both values when the source changed since Lodge read it", async () => {
    state.error = new ApiRequestError({
      status: 409,
      message: "The source changed",
      rawDetail: {
        message: "The source changed",
        source_writeback: [
          outcome({
            status: "conflict_refused",
            lodge_value: "Scoped",
            source_current_values: ["Closed"],
          }),
        ],
      },
    });
    await openAndSave();
    const refusal = document.body.querySelector('[data-testid="source-writeback-refusal"]');
    expect(refusal?.textContent).toBe(
      "pipeline_stage changed in Site Log / Repairs, cell F12 since Lodge read it. Your edit: Scoped. The source now holds: Closed. Nothing was saved; review the source value and edit again.",
    );
    expect(onSaved).not.toHaveBeenCalled();
    expect(state.toasts.error).toEqual([]);
    expect(document.body.querySelector("form")).not.toBeNull();
  });

  it("keeps the generic error for a refusal that is not a write-back", async () => {
    state.error = new ApiRequestError({ status: 409, message: "Name taken", rawDetail: "Name taken" });
    await openAndSave();
    expect(state.toasts.error).toEqual(["Name taken"]);
    expect(document.body.querySelector('[data-testid="source-writeback-refusal"]')).toBeNull();
  });
});
