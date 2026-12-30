// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchAppWorkspaceSource, reportAppDiagnostics } from "./api";
import type { AppWorkspaceRead } from "./types";
import { useAppWorkspacePreviewBuild } from "./useAppWorkspacePreviewBuild";

const mocks = vi.hoisted(() => ({ compile: vi.fn() }));

vi.mock("./appCompileCache", () => ({ compileAppSourceCached: mocks.compile }));
vi.mock("./api", () => ({ fetchAppWorkspaceSource: vi.fn(), reportAppDiagnostics: vi.fn() }));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({ locale: "en", t: (text: string) => text }),
}));

type Hook = ReturnType<typeof useAppWorkspacePreviewBuild>;
let hook: Hook;
let root: Root;

function Harness() {
  hook = useAppWorkspacePreviewBuild({ workspaceId: "app-1", setWorkspace: vi.fn(), setView: vi.fn() });
  return null;
}

const saved = { revision: 7, source_files: { "src/App.tsx": "export default 1" }, dependencies: {} } as unknown as AppWorkspaceRead;

beforeEach(async () => {
  mocks.compile.mockResolvedValue({ javascript: "js", css: "", warnings: [] });
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
});

afterEach(async () => {
  await act(async () => root.render(null));
});

it("builds the new revision when the run's own save clears the old preview", async () => {
  // Saving a new revision clears the preview, as a plain save does.
  await act(async () => {
    await hook.runSavedWorkspace(async () => {
      hook.invalidateBuild();
      return saved;
    });
  });

  expect(mocks.compile).toHaveBeenCalledWith(saved.source_files, saved.dependencies);
  expect(hook.build.status).toBe("ready");
  expect(hook.previewStatus).toBe("starting");
  expect(hook.runRevision).toBe(7);
});

it("drops a run that a later reload superseded while it compiled", async () => {
  let finishCompile: (value: unknown) => void = () => {};
  mocks.compile.mockReturnValue(new Promise((resolve) => { finishCompile = resolve; }));

  let running: Promise<void> = Promise.resolve();
  await act(async () => {
    running = hook.runSavedWorkspace(async () => saved);
  });
  await act(async () => {
    hook.invalidateBuild();
    finishCompile({ javascript: "js", css: "", warnings: [] });
    await running;
  });

  expect(hook.build.status).toBe("idle");
  expect(hook.previewStatus).toBe("not_run");
});

it("shows a save that throws as a failed build", async () => {
  await act(async () => {
    await hook.runSavedWorkspace(async () => {
      throw new Error("Save failed.");
    });
  });

  expect(hook.build).toEqual({ status: "error", message: "Save failed." });
  expect(hook.previewStatus).toBe("error");
});

it("tells an app that never drew anything from one that is running with an error", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const settled = (elements: number) =>
    ({ console: [], rendered: { element_count: elements }, screenshot: null }) as unknown as Parameters<
      Hook["handlePreviewDiagnostics"]
    >[1];
  vi.mocked(reportAppDiagnostics).mockResolvedValue(undefined as never);
  await act(async () => hook.handlePreviewReady());
  await act(async () => hook.handlePreviewError("Request failed"));
  await act(async () => hook.handlePreviewDiagnostics(7, settled(40)));
  expect(hook.previewFailedToOpen).toBe(false);

  await act(async () => hook.handlePreviewDiagnostics(7, settled(0)));
  expect(hook.previewFailedToOpen).toBe(true);
  expect(console.error).toHaveBeenCalledWith("Request failed");
});

it("restarts the app after the agent used it and keeps the report of what it saw", async () => {
  vi.mocked(fetchAppWorkspaceSource).mockResolvedValue(saved as never);
  vi.mocked(reportAppDiagnostics).mockReset().mockResolvedValue(undefined as never);
  const steps = [{ do: "click" as const, on: "Rosters" }];
  const seen = (text: string) =>
    ({ console: [], rendered: { element_count: 3, body_text_sample: text }, screenshot: null, steps: [] }) as unknown as Parameters<
      Hook["handlePreviewDiagnostics"]
    >[1];

  await act(async () => { await hook.runLatestRevision(7, steps); });
  expect(hook.runSteps).toEqual(steps);
  const clickedRun = hook.runId;

  await act(async () => hook.handlePreviewDiagnostics(7, seen("Rosters")));
  expect(hook.runSteps).toEqual([]);
  expect(hook.runId).toBe(clickedRun + 1);

  await act(async () => hook.handlePreviewDiagnostics(7, seen("First screen")));
  expect(hook.runId).toBe(clickedRun + 1);
  expect(reportAppDiagnostics).toHaveBeenCalledTimes(1);
  expect(vi.mocked(reportAppDiagnostics).mock.calls[0][1].rendered).toMatchObject({
    body_text_sample: "Rosters",
  });
});
