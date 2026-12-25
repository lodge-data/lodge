// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { invalidateApiReads } from "@/api/readScope";
import { forgetEntityDetailReads } from "@/modules/network-analysis/entityDetailReads";
import { DataRecordInspector } from "./DataRecordInspector";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n", () => ({ defineText: (value: string) => value, useI18n: () => ({ t: translate }) }));
vi.mock("@/modules/network-analysis/EntityDetailPanel", () => ({
  EntityDetailPanel: ({
    entity,
  }: {
    entity: { canonical_name: string } | null;
  }) => <output>{entity?.canonical_name ?? "Loading"}</output>,
}));
const translate = (value: string) => value;
const noop = () => {};
let root: Root;
let container: HTMLDivElement;
const render = () =>
  act(async () =>
    root.render(
      <DataRecordInspector
        projectId="project"
        id="record"
        onClose={noop}
        onNavigate={noop}
      />,
    ),
  );

beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  forgetEntityDetailReads();
  vi.clearAllMocks();
  container = document.createElement("div");
  root = createRoot(container);
});
afterEach(async () => act(async () => root.unmount()));

it("hides prior details and reloads when the authorized read scope changes", async () => {
  let resolve!: (value: never) => void;
  let fullCall = 0;
  vi.mocked(apiFetch).mockImplementation((path) => {
    if (String(path).includes("include_relationships=false")) {
      return new Promise(() => {});
    }
    fullCall += 1;
    if (fullCall === 1) {
      return Promise.resolve({ canonical_name: "Finance details" } as never);
    }
    return new Promise((done) => {
      resolve = done;
    });
  });
  await render();
  expect(container.textContent).toBe("Finance details");
  invalidateApiReads();
  await render();
  expect(container.textContent).toBe("Loading");
  await act(async () =>
    resolve({ canonical_name: "Operations details" } as never),
  );
  expect(container.textContent).toBe("Operations details");
  expect(fullCall).toBe(2);
});

it("discards an earlier scope's late result", async () => {
  let resolve!: (value: never) => void;
  let firstSignal: AbortSignal | null | undefined;
  let fullCall = 0;
  vi.mocked(apiFetch).mockImplementation((path, init) => {
    if (String(path).includes("include_relationships=false")) {
      return new Promise(() => {});
    }
    fullCall += 1;
    if (fullCall === 1) {
      firstSignal = init?.signal;
      return new Promise((done) => {
        resolve = done;
      });
    }
    return Promise.resolve({ canonical_name: "Current details" } as never);
  });
  await render();
  invalidateApiReads();
  await render();
  await act(async () => resolve({ canonical_name: "Old details" } as never));
  expect(container.textContent).toBe("Current details");
  expect(firstSignal?.aborted).toBe(true);
});

it("shows staged summary immediately while full relationships load", async () => {
  let resolveFull!: (value: never) => void;
  vi.mocked(apiFetch).mockImplementation((path) => {
    if (String(path).includes("include_relationships=false")) {
      return Promise.resolve({ canonical_name: "Fast summary" } as never);
    }
    return new Promise((done) => {
      resolveFull = done;
    });
  });
  await render();
  expect(container.textContent).toBe("Fast summary");
  await act(async () =>
    resolveFull({ canonical_name: "Full details" } as never),
  );
  expect(container.textContent).toBe("Full details");
});

it("opens details without computing project-wide graph metrics", async () => {
  vi.mocked(apiFetch).mockResolvedValue({
    canonical_name: "Record details",
  } as never);
  await render();
  const detailCall = vi
    .mocked(apiFetch)
    .mock.calls.find(([path]) =>
      new URLSearchParams(String(path).split("?")[1]).get("relationship_limit") ===
      "32",
    );
  expect(detailCall).toBeDefined();
  const [path] = detailCall!;
  expect(new URLSearchParams(path.split("?")[1]).get("include_metrics")).toBe(
    "false",
  );
  expect(
    new URLSearchParams(path.split("?")[1]).get("relationship_limit"),
  ).toBe("32");
  expect(container.textContent).toBe("Record details");
});
