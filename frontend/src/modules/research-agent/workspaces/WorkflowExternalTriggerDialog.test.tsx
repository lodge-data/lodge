// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WorkflowExternalTriggerDialog } from "./WorkflowExternalTriggerDialog";
import type { ManagedPipelineTriggerRead } from "@/modules/pipelines/api";

vi.mock("@/modules/pipelines/api", () => ({
  getExternalTriggerStatus: () =>
    Promise.resolve({ provisioned: false, endpoint_path: null }),
  listExternalTriggerDeliveries: () => Promise.resolve([]),
  rotateExternalTriggerSecret: vi.fn(),
  testExternalTrigger: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const host = document.createElement("div");
document.body.appendChild(host);
const root = createRoot(host);
const trigger = {
  id: "a0000108-0000-4000-9000-000000000108",
  display_name: "game_upload",
  config: {},
} as unknown as ManagedPipelineTriggerRead;

beforeEach(() => vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true));
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
});

it("shows the whole endpoint and the literal signing contract", async () => {
  await act(async () =>
    root.render(
      <WorkflowExternalTriggerDialog
        trigger={trigger}
        open
        onOpenChange={vi.fn()}
        onTestStarted={vi.fn()}
      />,
    ),
  );
  const endpoint = [...document.querySelectorAll("code")].find((code) =>
    code.textContent?.endsWith(`/api/external-triggers/${trigger.id}/events`),
  )!;
  // The URL wraps instead of hiding its tail behind an ellipsis.
  expect(endpoint.className).toContain("break-all");
  expect(endpoint.className).not.toContain("truncate");
  const contract = document.body.textContent ?? "";
  expect(contract).toContain("X-Lodge-Signature: v1=<hex>");
  expect(contract).toContain("Sign timestamp.event-id.raw-body and send it as");
});
