// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/client";
import { RelationshipRemoveButton } from "./RelationshipRemoveButton";

const state = vi.hoisted(() => ({
  approve: true,
  deleteError: null as unknown,
  calls: [] as Array<{ path: string; method?: string }>,
  toasts: { success: [] as string[], error: [] as string[] },
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: async (path: string, init?: RequestInit) => {
    state.calls.push({ path, method: init?.method });
    if (state.deleteError) throw state.deleteError;
    return undefined;
  },
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => async () => state.approve,
}));
vi.mock("@/lib/toastBus", () => ({
  showSuccessToast: (message: string) => state.toasts.success.push(message),
  showErrorToast: (message: string) => state.toasts.error.push(message),
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;
const removed = vi.fn();
const PROJECT = "11111111-1111-4111-8111-111111111111";

beforeEach(() => {
  state.approve = true;
  state.deleteError = null;
  state.calls = [];
  state.toasts = { success: [], error: [] };
  removed.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function clickRemove() {
  await act(async () =>
    root.render(
      <RelationshipRemoveButton
        projectId={PROJECT}
        relationshipId="rel-1"
        linkLabel="Covers game"
        otherName="Ohio State at Wisconsin"
        onRemoved={removed}
      />,
    ),
  );
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="Remove this link"]')!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

it("deletes the link in this project after the person confirms", async () => {
  await clickRemove();
  expect(state.calls).toEqual([
    { path: `/ontology/relationships/rel-1?project_id=${PROJECT}`, method: "DELETE" },
  ]);
  expect(removed).toHaveBeenCalledTimes(1);
  expect(state.toasts.success).toEqual(["Link removed"]);
});

it("does nothing when the person cancels", async () => {
  state.approve = false;
  await clickRemove();
  expect(state.calls).toEqual([]);
  expect(removed).not.toHaveBeenCalled();
});

it("explains a link that is already gone", async () => {
  state.deleteError = new ApiRequestError({ status: 404, message: "Not found" });
  await clickRemove();
  expect(state.toasts.error).toEqual([
    "That record or link no longer exists, or you cannot read it.",
  ]);
  expect(removed).not.toHaveBeenCalled();
});
