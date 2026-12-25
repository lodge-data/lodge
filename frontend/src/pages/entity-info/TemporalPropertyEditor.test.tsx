// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/response";
import { TemporalPropertyEditor } from "./TemporalPropertyValue";

const state = vi.hoisted(() => ({
  response: null as unknown,
  error: null as unknown,
  toasts: { success: [] as string[], warning: [] as string[] },
}));
vi.mock("@/api/client", () => ({
  apiFetch: async () => {
    if (state.error) throw state.error;
    return state.response;
  },
}));
vi.mock("@/lib/toastBus", () => ({
  showSuccessToast: (message: string) => state.toasts.success.push(message),
  showErrorToast: vi.fn(),
  showWarningToast: (message: string) => state.toasts.warning.push(message),
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;
const onSaved = vi.fn(async () => undefined);

beforeEach(() => {
  state.response = {};
  state.error = null;
  state.toasts = { success: [], warning: [] };
  onSaved.mockClear();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

function setInput(input: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function saveDatedValue() {
  await act(async () =>
    root.render(
      <TemporalPropertyEditor
        entityId="e-1"
        property="pipeline_stage"
        initialValue="Scoped"
        onSaved={onSaved}
      />,
    ),
  );
  const trigger = host.querySelector<HTMLButtonElement>(
    'button[aria-label="Add dated value for pipeline_stage"]',
  );
  await act(async () => trigger!.click());
  const form = document.body.querySelector<HTMLFormElement>('[data-testid="temporal-value-fix"]');
  const validFrom = form!.querySelector<HTMLInputElement>('input[aria-label="Valid from"]');
  await act(async () => setInput(validFrom!, "2026-12-01"));
  await act(async () => form!.requestSubmit());
}

describe("source write-back feedback for a dated value", () => {
  it("names where the dated value was written", async () => {
    state.response = {
      source_writeback: [
        {
          property: "pipeline_stage",
          mapping_name: "Recruiting pipeline",
          status: "written",
          locations: ["Site Log / Repairs, cell F12"],
          source_current_values: [],
        },
      ],
    };
    await saveDatedValue();
    expect(onSaved).toHaveBeenCalledOnce();
    expect(state.toasts.success).toEqual([
      "Dated value saved. Written to Site Log / Repairs, cell F12.",
    ]);
  });

  it("says nothing extra for a value that was not read from a source", async () => {
    await saveDatedValue();
    expect(onSaved).toHaveBeenCalledOnce();
    expect(state.toasts.success).toEqual([]);
    expect(state.toasts.warning).toEqual([]);
  });

  it("shows both values when the source refused the dated value", async () => {
    state.error = new ApiRequestError({
      status: 409,
      message: "The source changed",
      rawDetail: {
        message: "The source changed",
        source_writeback: [
          {
            property: "pipeline_stage",
            mapping_name: "Recruiting pipeline",
            status: "conflict_refused",
            locations: ["Site Log / Repairs, cell F12"],
            lodge_value: "Scoped",
            source_current_values: ["Closed"],
          },
        ],
      },
    });
    await saveDatedValue();
    expect(onSaved).not.toHaveBeenCalled();
    expect(document.body.querySelector('[role="alert"]')?.textContent).toContain(
      "Your edit: Scoped. The source now holds: Closed.",
    );
  });
});
