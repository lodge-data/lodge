// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { setApiFetchTransport } from "@/api/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import * as api from "./api";
import { fetchAllRunHistory, fetchAvailableHistory } from "./historyApi";
import { fetchModelRuntimeCatalog } from "./runtimeApi";
import { fetchStandardModels } from "./standardModelApi";
import { ModelStudio } from "./ModelStudio";
import { useModelStudio, type ModelStudioState } from "./useModelStudio";

vi.mock("@/providers/ThemeProvider", () => ({ useTheme: () => ({ resolved: "light" }) }));
vi.mock("@/hooks/useAdminAccess", () => ({ useAdminCan: () => ({ canOpen: () => false }) }));
vi.mock("./api");
vi.mock("./historyApi");
vi.mock("./runtimeApi");
vi.mock("./standardModelApi");
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });

const model = {
  id: "model-one", project_id: "project-one", name: "Saved forecast",
  task_type: "video_events", training_spec: {}, release_policy: {}, input_schema: {}, output_schema: {},
} as api.ModelAsset;
const card = {
  id: "card-one", model_id: model.id, project_id: model.project_id,
  revision: 1, review_status: "draft", risk_rating: "low", hf_metadata: {},
  readme_markdown: "# Saved forecast\nThe retained model is available.",
} as api.ModelCard;
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
let root: ReturnType<typeof createRoot>;
let host: HTMLDivElement;
let state: ModelStudioState;
function Probe({ id = model.id }: { id?: string }) {
  state = useModelStudio(model.project_id, id);
  return <output>{state.card?.readme_markdown}</output>;
}
async function mount(content: ReactNode) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(content));
}
function studio(tab: "cards" | "runs" | "code" | "tracking" = "cards") {
  return <MemoryRouter><ModelStudio
    projectId={model.project_id} selectedModelId={model.id} creating={false}
    onStartCreate={vi.fn()} onCancelCreate={vi.fn()} onSelectModel={vi.fn()}
    tab={tab} onTabChange={vi.fn()}
  /></MemoryRouter>;
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchModels).mockResolvedValue([model]);
  vi.mocked(fetchStandardModels).mockResolvedValue([]);
  vi.mocked(api.fetchModelCard).mockResolvedValue(card);
  vi.mocked(api.fetchModelCardHistory).mockResolvedValue([card]);
  vi.mocked(api.fetchModelDeployments).mockResolvedValue([]);
  vi.mocked(api.fetchModelComputeCapacity).mockReturnValue(new Promise(() => {}));
  vi.mocked(api.fetchModelServingCapacity).mockReturnValue(new Promise(() => {}));
  vi.mocked(fetchModelRuntimeCatalog).mockReturnValue(new Promise(() => {}));
  vi.mocked(fetchAvailableHistory).mockReturnValue(new Promise(() => {}));
  vi.mocked(fetchAllRunHistory).mockReturnValue(new Promise(() => {}));
});
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  setApiFetchTransport(null);
});

it("renders the complete card while run history, capacity and runtimes are still pending", async () => {
  vi.mocked(api.fetchModelCardHistory).mockReturnValue(new Promise(() => {}));
  await mount(studio());
  expect(host.querySelector('[data-testid="hf-model-card"]')?.textContent).toContain("The retained model is available.");
  expect(host.textContent).not.toContain("Loading model evidence");
  expect(host.textContent).not.toContain("No saved revisions yet");
  expect(host.querySelector("select")?.disabled).toBe(true);
  expect(vi.mocked(fetchAvailableHistory).mock.calls.map((call) => call[1])).toEqual(["versions"]);
  await act(async () => root.render(studio("runs")));
  expect(host.textContent).toContain("Loading model evidence");
});

it("shows a card failure and allows retry without waiting for unrelated history", async () => {
  vi.mocked(api.fetchModelCard).mockRejectedValueOnce(new Error("Card temporarily unavailable"));
  await mount(studio());
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("Card temporarily unavailable");
  const retry = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Retry")!;
  await act(async () => retry.click());
  expect(host.querySelector('[data-testid="hf-model-card"]')?.textContent).toContain("The retained model is available.");
  expect(fetchAvailableHistory).toHaveBeenCalledTimes(1);
});

it("shares pending requests during refresh and renders results independently", async () => {
  const pending = deferred<api.ModelCard>();
  vi.mocked(api.fetchModelCard).mockReturnValue(pending.promise);
  await mount(<Probe />);
  await act(async () => { void state.refreshSelected(); void state.refreshSelected(); });
  expect(api.fetchModelCard).toHaveBeenCalledTimes(1);
  await act(async () => pending.resolve(card));
  expect(state.card?.id).toBe(card.id);
  expect(state.loadingResources.card).toBe(false);
  expect(state.loadingResources.runs).toBe(true);
});

it("ignores delayed responses from the previously selected model", async () => {
  const pending = deferred<api.ModelCard>();
  vi.mocked(api.fetchModelCard).mockReturnValueOnce(pending.promise).mockResolvedValue({ ...card, id: "card-two", model_id: "model-two" });
  await mount(<Probe />);
  await act(async () => root.render(<Probe id="model-two" />));
  await act(async () => pending.resolve(card));
  expect(state.card?.id).toBe("card-two");
  expect(state.loadingResources.card).toBe(false);
});

it("opens an unsupported saved tab on the card without requesting run history", async () => {
  vi.mocked(api.fetchModels).mockResolvedValue([{ ...model, task_type: "classification" }]);
  await mount(<MemoryRouter><ModelStudio
    projectId={model.project_id} selectedModelId={model.id} creating={false}
    onStartCreate={vi.fn()} onCancelCreate={vi.fn()} onSelectModel={vi.fn()}
    tab="code" onTabChange={vi.fn()}
  /></MemoryRouter>);
  expect(host.querySelector('[data-testid="hf-model-card"]')).not.toBeNull();
  expect(vi.mocked(fetchAvailableHistory).mock.calls.some((call) => call[1] === "runs")).toBe(false);
});


it("starts the code editor immediately and loads run history only when output is opened", async () => {
  const requests: string[] = [];
  setApiFetchTransport(async (path) => {
    requests.push(path);
    if (path.endsWith("/source")) return Response.json({ revision: 1, base_version_id: null, files: {}, locked_entries: [] });
    return new Promise<Response>(() => {});
  });
  await mount(studio("code"));
  expect(requests).toContain(`/models/${model.id}/source`);
  expect(host.querySelector('[data-testid="model-code-workbench"]')).not.toBeNull();
  expect(host.querySelector('[aria-label="Opening editor…"]')).not.toBeNull();
  expect(vi.mocked(fetchAvailableHistory).mock.calls.some((call) => call[1] === "runs")).toBe(false);
  const output = host.querySelector('[aria-label="Toggle output"]') as HTMLButtonElement;
  await act(async () => output.click());
  expect(vi.mocked(fetchAvailableHistory).mock.calls.some((call) => call[1] === "runs")).toBe(true);
  expect(host.querySelector('[aria-label="Loading runs..."]')).not.toBeNull();
  expect(host.querySelector('[data-testid="run-console-empty"]')).toBeNull();
});

it("shows shaped placeholders and revalidates loaded history when changing tabs", async () => {
  const history = deferred<{ items: api.ModelRun[]; missingEvidence: number }>();
  vi.mocked(fetchAvailableHistory).mockImplementation((_id, kind) => kind === "runs" ? history.promise as never : new Promise(() => {}));
  await mount(studio("runs"));
  expect(host.querySelector('[data-testid="model-studio-skeleton"]')).not.toBeNull();
  await act(async () => history.resolve({ items: [], missingEvidence: 0 }));
  expect(host.querySelector('[data-testid="model-studio-skeleton"]')).toBeNull();
  await act(async () => root.render(studio("tracking")));
  expect(fetchAllRunHistory).toHaveBeenCalledTimes(1);
});

it("keeps a run created while its history request was still loading", async () => {
  const history = deferred<{ items: api.ModelRun[]; missingEvidence: number }>();
  vi.mocked(fetchAvailableHistory).mockImplementation((_id, kind) => kind === "runs" ? history.promise as never : new Promise(() => {}));
  function RunsProbe() {
    state = useModelStudio(model.project_id, model.id, "runs");
    return null;
  }
  await mount(<RunsProbe />);
  await act(async () => state.replaceRun({ id: "new-run", model_id: model.id, status: "running" } as api.ModelRun));
  await act(async () => history.resolve({ items: [], missingEvidence: 0 }));
  expect(state.runs.map((run) => run.id)).toContain("new-run");
});


it("clears previously loaded run history if access is revoked on returning to a tab", async () => {
  vi.mocked(fetchAvailableHistory).mockImplementation((_id, kind) => {
    if (kind !== "runs") return new Promise(() => {});
    return Promise.resolve({ items: [{ id: "old-run", status: "succeeded" }], missingEvidence: 0, pendingVerification: 0, restricted: 0 }) as never;
  });
  vi.mocked(fetchAllRunHistory)
    .mockResolvedValueOnce({ items: [{ id: "old-run" }], missingEvidence: 0, pendingVerification: 0, restricted: 0 })
    .mockRejectedValueOnce(new Error("Access revoked"));
  function SelectedProbe({ tab }: { tab: "runs" | "cards" }) {
    state = useModelStudio(model.project_id, model.id, tab);
    return null;
  }
  await mount(<SelectedProbe tab="runs" />);
  expect(state.runs).toHaveLength(1);
  await act(async () => root.render(<SelectedProbe tab="cards" />));
  await act(async () => root.render(<SelectedProbe tab="runs" />));
  expect(state.runs).toHaveLength(0);
  expect(state.errors.runs).toBe("Access revoked");
});

it("clears the recent preview if a later page refuses access", async () => {
  const full = deferred<{ items: api.ModelRun[]; missingEvidence: number; pendingVerification: number; restricted: number }>();
  vi.mocked(fetchAvailableHistory).mockResolvedValue({ items: [{ id: "recent" }], missingEvidence: 0, pendingVerification: 0, restricted: 0 });
  vi.mocked(fetchAllRunHistory).mockReturnValue(full.promise as never);
  function RunsProbe() {
    state = useModelStudio(model.project_id, model.id, "runs");
    return null;
  }
  await mount(<RunsProbe />);
  expect(state.runs.map((run) => run.id)).toEqual(["recent"]);
  await act(async () => full.reject(new Error("Access revoked")));
  expect(state.runs).toEqual([]);
  expect(state.errors.runs).toBe("Access revoked");
});

it("shows verified recent history while the full tracking history loads", async () => {
  const fullRuns = deferred<{ items: api.ModelRun[]; missingEvidence: number; pendingVerification: number; restricted: number }>();
  const fullVersions = deferred<{ items: api.ModelVersion[]; missingEvidence: number; pendingVerification: number; restricted: number }>();
  const recentRun = { id: "recent-run", model_id: model.id, status: "succeeded", phase: "complete", run_kind: "batch_predict", created_at: "2026-11-05T00:00:00Z" } as api.ModelRun;
  vi.mocked(fetchAvailableHistory).mockImplementation((_id, kind, page) => {
    if (page) return Promise.resolve({ items: kind === "runs" ? [recentRun] : [], missingEvidence: 0, pendingVerification: 0, restricted: 0 }) as never;
    return fullVersions.promise as never;
  });
  vi.mocked(fetchAllRunHistory).mockReturnValue(fullRuns.promise as never);
  await mount(studio("tracking"));
  expect(host.querySelector('[data-testid="model-studio-skeleton"]')).toBeNull();
  expect(host.textContent).toContain("Loading more saved model history");
  await act(async () => root.render(studio("runs")));
  await act(async () => root.render(studio("tracking")));
  expect(host.textContent).toContain("Loading more saved model history");
  await act(async () => {
    fullRuns.resolve({ items: [recentRun], missingEvidence: 0, pendingVerification: 0, restricted: 0 });
    fullVersions.resolve({ items: [], missingEvidence: 0, pendingVerification: 0, restricted: 0 });
  });
  expect(host.textContent).not.toContain("Loading more saved model history");
});

it("lists the versions this person can open and counts the ones they cannot", async () => {
  const version = { id: "v63", model_id: model.id, version: 63, state: "candidate", created_at: "2026-12-11T00:00:00Z" } as api.ModelVersion;
  vi.mocked(fetchAvailableHistory).mockImplementation((_id, kind, page) => Promise.resolve(
    kind === "versions" ? { items: [version], missingEvidence: 0, pendingVerification: 0, restricted: page ? 0 : 6 }
      : { items: [], missingEvidence: 0, pendingVerification: 0, restricted: 0 },
  ) as never);
  vi.mocked(fetchAllRunHistory).mockResolvedValue({ items: [], missingEvidence: 0, pendingVerification: 0, restricted: 0 });
  await mount(studio("tracking"));
  expect(host.textContent).toContain("you do not have access to: 6. They are not shown here.");
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it("shows the portfolio skeleton while models load and stops it on failure", async () => {
  const models = deferred<api.ModelAsset[]>();
  vi.mocked(api.fetchModels).mockReturnValue(models.promise);
  await mount(studio());
  expect(host.querySelectorAll('[aria-label="Loading models…"]').length).toBeGreaterThan(0);
  await act(async () => models.reject(new Error("Model list unavailable")));
  expect(host.querySelector('[aria-label="Loading models…"]')).toBeNull();
  expect(host.textContent).toContain("Model list unavailable");
});


it("ignores an earlier model's delayed mutation after switching selection", async () => {
  await mount(<Probe />);
  const updateOldModel = state.replaceRun;
  await act(async () => root.render(<Probe id="model-two" />));
  await act(async () => updateOldModel({ id: "old-run", model_id: model.id, status: "running" } as api.ModelRun));
  expect(state.runs).toEqual([]);
});
