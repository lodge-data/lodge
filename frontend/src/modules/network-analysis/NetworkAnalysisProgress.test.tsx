// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { apiReadScope, invalidateApiReads } from "@/api/readScope";
import { NETWORK_PREPARATION_EVENT } from "@/api/networkPreparation";
import { TooltipProvider } from "@/components/ui/tooltip";
import { NetworkAnalysisProgress } from "./NetworkAnalysisProgress";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn().mockResolvedValue({}) }));
let root: Root;
let container: HTMLDivElement;
const render = () => root.render(<TooltipProvider><NetworkAnalysisProgress projectId="p" /></TooltipProvider>);
function progress(status: string, projectId = "p", cancelled = false) {
  window.dispatchEvent(new CustomEvent(NETWORK_PREPARATION_EVENT, { detail: {
    projectId, scope: apiReadScope(),
    request: { id: "job", status, stage: "graph_pagerank", rows_processed: 7, rows_total: 100, cancel_requested_at: cancelled ? "2026-10-23T12:00:00Z" : null },
  }}));
}
beforeEach(async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => render());
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.clearAllMocks();
});

it("shows compact persisted progress and cancels the owned job", async () => {
  await act(async () => progress("running"));
  expect(container.textContent).toContain("Calculating relevance");
  expect(container.textContent).toContain("7/100");
  const cancel = container.querySelector<HTMLButtonElement>('button[aria-label="Cancel analysis"]');
  expect(cancel).not.toBeNull();
  await act(async () => cancel!.click());
  expect(apiFetch).toHaveBeenCalledWith("/network/graph/binary/artifact-requests/job/cancel", { method: "POST" });
  await act(async () => progress("running", "p", true));
  expect(container.textContent).toContain("Cancelling analysis");
  await act(async () => progress("cancelled"));
  expect(container.querySelector('[role="status"]')).toBeNull();
});

it("does not show another project's work or a previous credential scope", async () => {
  await act(async () => progress("running", "other"));
  expect(container.textContent).toBe("");
  await act(async () => progress("running"));
  expect(container.textContent).toContain("Calculating relevance");
  invalidateApiReads();
  await act(async () => render());
  expect(container.textContent).toBe("");
});
