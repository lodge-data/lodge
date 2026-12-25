// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import * as api from "@/modules/models/api";
import { fetchAvailableHistory } from "@/modules/models/historyApi";

import { ModelAssetInfoPage } from "./ModelAssetInfoPage";

vi.mock("@/modules/models/api");
vi.mock("@/modules/models/historyApi");
vi.mock("@/modules/asset-info/AssetInfoLayout", () => ({
  AssetInfoLayout: ({ children }: { children: ReactNode }) => (
    <main>{children}</main>
  ),
  AssetInfoSection: ({ children }: { children: ReactNode }) => (
    <section>{children}</section>
  ),
  LoadingView: () => null,
  ErrorView: () => null,
  PropertiesCard: ({
    fields,
  }: {
    fields: Array<{ label: string; value: ReactNode }>;
  }) => (
    <dl>
      {fields.map((field) => (
        <div key={field.label}>
          <dt>{field.label}</dt>
          <dd>{field.value}</dd>
        </div>
      ))}
    </dl>
  ),
}));
vi.mock("@/modules/asset-info/AssetInfoCommonSections", () => ({
  AssetInfoCommonSections: () => null,
}));
vi.mock("@/modules/asset-info/useAssetFetch", () => ({
  useAssetFetch: () => ({
    status: "ready",
    data: {
      id: "model-one",
      project_id: "project-one",
      name: "Possession proposals",
      task_type: "classification",
      training_spec: {},
      release_policy: {},
      output_schema: {},
      input_schema: { columns: [] },
      config_version: 1,
    },
  }),
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot>;
let host: HTMLDivElement;

async function mount() {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter
        initialEntries={["/projects/project-one/models/model-one/info"]}
      >
        <Routes>
          <Route
            path="/projects/:projectId/models/:modelId/info"
            element={<ModelAssetInfoPage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

function lifecycleValue(label: string) {
  const term = [...host.querySelectorAll("*")].find(
    (node) => node.children.length === 0 && node.textContent === label,
  );
  return term?.parentElement?.textContent?.replace(label, "").trim();
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchModelCard).mockResolvedValue(null as never);
  vi.mocked(api.fetchModelDeployments).mockResolvedValue([]);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
});

it("counts verifiable history, says what is hidden, and never shows a failed list as empty", async () => {
  vi.mocked(fetchAvailableHistory).mockImplementation(async (_model, kind) => {
    if (kind === "releases") throw new Error("Release history is unavailable");
    return {
      items:
        kind === "versions"
          ? [{ id: "v19", version: 19, state: "approved" }]
          : [{ id: "run-a" }, { id: "run-b" }],
      missingEvidence: kind === "versions" ? 1 : 11,
      pendingVerification: 0,
      restricted: kind === "versions" ? 6 : 0,
    } as never;
  });
  await mount();
  expect(fetchAvailableHistory).toHaveBeenCalledWith("model-one", "runs");
  expect(lifecycleValue("Versions")).toBe("1");
  expect(lifecycleValue("Training and evaluation runs")).toBe("2");
  expect(lifecycleValue("Active releases")).toBe("—");
  expect(host.textContent).toContain("Some saved model history is hidden");
  expect(host.textContent).toContain("you do not have access to: 6. They are not shown here.");
});

it("asks again while saved history is still being checked", async () => {
  vi.useFakeTimers();
  let pending = 3;
  vi.mocked(fetchAvailableHistory).mockImplementation(async (_model, kind) => {
    const result = {
      items: [],
      missingEvidence: 0,
      pendingVerification: kind === "runs" ? pending : 0,
    };
    return result as never;
  });
  await mount();
  expect(host.textContent).toContain("Checking 3 more saved runs and versions");
  pending = 0;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3000);
  });
  expect(host.textContent).not.toContain("Checking");
  // Only the history lists are re-read; the card and deployments load once.
  expect(api.fetchModelCard).toHaveBeenCalledTimes(1);
  expect(api.fetchModelDeployments).toHaveBeenCalledTimes(1);
  const calls = vi.mocked(fetchAvailableHistory).mock.calls.length;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10_000);
  });
  expect(vi.mocked(fetchAvailableHistory).mock.calls.length).toBe(calls);
});
