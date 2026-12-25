// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ModelAsset, ModelComputeCapacity, ModelVersion } from "./api";
import { VideoModelRunDialog } from "./VideoModelRunDialog";

vi.mock("@/components/ui/dialog", () => ({
  Dialog: ({ open, children }: { open: boolean; children: ReactNode }) => open ? <div>{children}</div> : null,
  DialogContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogDescription: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogHeader: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
vi.mock("./api", async (load) => ({
  ...await load<typeof import("./api")>(),
  fetchModelTables: vi.fn().mockResolvedValue([]),
}));
vi.mock("./videoModelApi", async (load) => ({
  ...await load<typeof import("./videoModelApi")>(),
  fetchProjectVideos: vi.fn().mockResolvedValue([{ id: "video", name: "Game" }]),
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const model = { id: "model", project_id: "project" } as ModelAsset;
const capacity = {
  profiles: [{ id: "gpu", provider: "self_hosted", display_name: "GPU", max_runtime_seconds: 3600, hourly_rate_microusd: 1, runners_online: 1 }],
  per_run_limit_microusd: 100, monthly_remaining_microusd: 100,
} as ModelComputeCapacity;
const version = (id: string, number: number) => ({
  id, version: number, state: "approved", input_schema: { inputs: { prediction: "video" }, run_kinds: ["batch_predict"] },
}) as unknown as ModelVersion;
const versions = [version("candidate", 51), version("production", 49)];
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

function dialog(open: boolean, rows = versions, initialVersionId?: string, draft = false) {
  return <VideoModelRunDialog model={model} capacity={capacity} versions={rows} open={open}
    initialVersionId={initialVersionId} onOpenChange={vi.fn()} onCreated={vi.fn()}
    draft={draft ? { revision: 1, versionId: "production", runKinds: ["batch_predict"] } : null} />;
}
function versionSelect() {
  return Array.from(host.querySelectorAll("label")).find((label) => label.textContent?.includes("Model version"))!
    .querySelector("select") as HTMLSelectElement;
}
async function render(node: ReactNode) { await act(async () => root.render(node)); }

beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); });

it("requires a deliberate choice when several approved versions exist and resets on reopening", async () => {
  await render(dialog(true));
  expect(versionSelect().value).toBe("");
  expect(host.textContent).not.toContain("Upload a video to this project first.");
  const run = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Run")!;
  expect(run.disabled).toBe(true);
  await act(async () => { versionSelect().value = "production"; versionSelect().dispatchEvent(new Event("change", { bubbles: true })); });
  expect(versionSelect().value).toBe("production");
  expect(run.disabled).toBe(false);
  await render(dialog(false));
  await render(dialog(true));
  expect(versionSelect().value).toBe("");
});

it("uses the specifically requested version and waits for it to arrive", async () => {
  await render(dialog(true, versions, "production"));
  expect(versionSelect().value).toBe("production");
  await render(dialog(false));
  await render(dialog(true, [versions[0]], "production"));
  expect(versionSelect().value).toBe("");
  await render(dialog(true, versions, "production"));
  expect(versionSelect().value).toBe("production");
});

it("requires a choice even when a partial list contains only one version", async () => {
  await render(dialog(true, [versions[0]]));
  expect(versionSelect().value).toBe("");
  await render(dialog(true));
  expect(versionSelect().value).toBe("");
  await act(async () => { versionSelect().value = "production"; versionSelect().dispatchEvent(new Event("change", { bubbles: true })); });
  await render(dialog(true, [versions[0], versions[1], version("another", 52)]));
  expect(versionSelect().value).toBe("production");
});

it("keeps a saved draft bound to its explicitly selected base version", async () => {
  await render(dialog(true, versions, undefined, true));
  expect(versionSelect().value).toBe("production");
});
