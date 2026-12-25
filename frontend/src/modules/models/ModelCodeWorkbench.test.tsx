// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import { ModelCodeWorkbench } from "./ModelCodeWorkbench";
import { ModelSourceStart } from "./ModelSourceStart";
import { useModelSource } from "./useModelSource";
import type { ModelAsset, ModelComputeCapacity, ModelVersion } from "./api";

vi.mock("@/providers/ThemeProvider", () => ({
  useTheme: () => ({ resolved: "light" }),
}));
vi.mock("./VideoModelRunDialog", () => ({
  VideoModelRunDialog: ({ draft }: { draft: { revision: number } }) => (
    <div data-testid="run-dialog">{draft.revision}</div>
  ),
}));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
const version = {
  id: "version-1",
  version: 15,
  training_summary: { bundle: {} },
} as ModelVersion;
const source = {
  revision: 1,
  base_version_id: version.id,
  files: {
    "main.py": "print('hello')",
    "lodge-model.json": '{"entrypoints":{"evaluate":["python","main.py"]}}',
  },
  locked_entries: [],
};
const session = {
  id: "editor-1",
  workspace_revision: 1,
  expires_at: "2099-01-01T00:00:00Z",
  launch_url: "https://ide.lodge.test/sessions/editor-1/#exchange_token=token",
};

function bundleJob(overrides: Record<string, unknown>) {
  return {
    id: "job-1",
    model_id: "model-1",
    operation: "start_source",
    status: "queued",
    phase: "Waiting for a worker",
    bytes_done: 0,
    bytes_total: null,
    cancel_requested: false,
    error: null,
    model_version: null,
    source_revision: null,
    created_at: "2026-11-15T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

async function mount(node: React.ReactNode) {
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    root.render(node);
  });
}
async function click(selector: string) {
  await act(async () => {
    (host.querySelector(selector) as HTMLButtonElement).click();
  });
}
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});

it("shows source preparation immediately and submits a single start even on a double click", async () => {
  let finish!: (response: Response) => void;
  let requests = 0;
  setApiFetchTransport(async (_path, init) => {
    if (init?.method === "POST") {
      requests += 1;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }
    return Response.json({ ...source, revision: 0, files: {} });
  });
  function Start() {
    const state = useModelSource("model-1");
    return (
      <ModelSourceStart
        versions={[version]}
        busy={state.busy}
        error={state.error}
        replacing={false}
        onStart={async (origin) => {
          await state.start(origin);
        }}
        onCancel={null}
      />
    );
  }
  await mount(<Start />);
  await act(async () => {
    const button = host.querySelector(
      '[data-testid="start-from-version"]',
    ) as HTMLButtonElement;
    button.click();
    button.click();
  });
  expect(requests).toBe(1);
  expect(host.textContent).toContain("Preparing source…");
  expect(host.querySelector('[role="status"]')?.textContent).toContain(
    "Large model bundles",
  );
  expect((host.querySelector("select") as HTMLSelectElement).disabled).toBe(
    true,
  );
  await act(async () => {
    finish(Response.json(bundleJob({ status: "succeeded" }), { status: 202 }));
  });
});

it("shows how much of the version it has read and stops the start on request", async () => {
  const calls: string[] = [];
  let cancelled = false;
  setApiFetchTransport(async (path, init) => {
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.endsWith("/source/start"))
      return Response.json(bundleJob({ status: "queued" }), { status: 202 });
    if (path.endsWith("/bundle-jobs/job-1/cancel")) {
      cancelled = true;
      return Response.json(bundleJob({ status: "running", cancel_requested: true }));
    }
    if (path.endsWith("/bundle-jobs/job-1"))
      return Response.json(
        cancelled
          ? bundleJob({ status: "cancelled", cancel_requested: true })
          : bundleJob({ status: "running", bytes_done: 40, bytes_total: 100 }),
      );
    return Response.json({ ...source, revision: 0, files: {} });
  });
  await mount(
    <ModelCodeWorkbench
      model={{ id: "model-1", name: "Events" } as ModelAsset}
      versions={[version]}
      runs={[]}
      capacity={{} as ModelComputeCapacity}
      onRunCreated={vi.fn()}
      onVersionBuilt={vi.fn()}
    />,
  );
  await click('[data-testid="start-from-version"]');
  await vi.waitFor(
    () =>
      expect(host.querySelector('[role="status"]')?.textContent).toContain(
        "Reading the version’s files… 40%",
      ),
    { timeout: 3000 },
  );

  await click('[data-testid="source-start-stop"]');

  expect(calls).toContain("POST /models/model-1/bundle-jobs/job-1/cancel");
  await vi.waitFor(
    () => expect(host.querySelector('[role="alert"]')?.textContent).toContain("cancelled"),
    { timeout: 3000 },
  );
  expect(host.querySelector('[data-testid="source-start-stop"]')).toBeNull();
});

it("uses the shared VS Code frame, hides output initially, and runs its saved source revision", async () => {
  const calls: string[] = [];
  let refuseSave = false;
  let open!: (response: Response) => void;
  setApiFetchTransport(async (path, init) => {
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.endsWith("/source")) return Response.json(source);
    if (path.endsWith("/ide-sessions"))
      return new Promise<Response>((resolve) => {
        open = resolve;
      });
    if (path.endsWith("/save"))
      return refuseSave
        ? Response.json(
            {
              detail: {
                code: "source_revision_conflict",
                message: "The source changed since you opened it.",
              },
            },
            { status: 409 },
          )
        : Response.json({ ...source, revision: 2 });
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    return Response.json({
      ...session,
      status: "active",
      sync_status: "materialized",
      ready: true,
    });
  });
  await mount(
    <ModelCodeWorkbench
      model={{ id: "model-1", name: "Events" } as ModelAsset}
      versions={[version]}
      runs={[]}
      capacity={{} as ModelComputeCapacity}
      onRunCreated={vi.fn()}
      onVersionBuilt={vi.fn()}
    />,
  );
  expect(host.textContent).toContain("Opening editor…");
  expect(host.querySelector('[data-testid="model-output-dock"]')).toBeNull();
  await act(async () => {
    open(Response.json(session));
  });
  expect(host.querySelector("iframe")?.getAttribute("title")).toBe(
    "Events editor",
  );
  expect(host.querySelector("iframe")?.getAttribute("sandbox")).toBe(
    "allow-same-origin allow-scripts",
  );
  const editorFrame = host.querySelector("iframe");
  await click('[aria-label="Toggle output"]');
  expect(
    host.querySelector('[data-testid="model-output-dock"]'),
  ).not.toBeNull();
  await click('[aria-label="Maximize output"]');
  await click('[aria-label="Restore output size"]');
  await click('[aria-label="Hide output"]');
  expect(host.querySelector("iframe")).toBe(editorFrame);
  expect(host.querySelector('[data-testid="model-output-dock"]')).toBeNull();
  await click('[data-testid="run-source"]');
  expect(calls).toContain("POST /models/model-1/ide-sessions/editor-1/save");
  expect(host.querySelector('[data-testid="run-dialog"]')?.textContent).toBe(
    "2",
  );
  refuseSave = true;
  await click('[aria-label="Save"]');
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "The source changed",
  );
  const reload = Array.from(host.querySelectorAll("button")).find(
    (node) => node.textContent === "Reload saved source",
  )!;
  await act(async () => {
    reload.click();
  });
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain(
    "Copy any unsaved changes",
  );
  await act(async () => {
    Array.from(document.querySelectorAll("button"))
      .find((node) => node.textContent === "Keep editing")!
      .click();
  });
  expect(host.querySelector("iframe")).toBe(editorFrame);
});

it("offers a new draft when the saved draft's base version is withheld, replacing its revision", async () => {
  const starts: Array<Record<string, unknown>> = [];
  setApiFetchTransport(async (path, init) => {
    if (path.endsWith("/source/start")) {
      starts.push(JSON.parse(String(init?.body)));
      return Response.json(bundleJob({ status: "succeeded", source_revision: 20 }), {
        status: 202,
      });
    }
    if (path.endsWith("/source"))
      return Response.json(
        {
          detail: {
            code: "model_source_base_unverifiable",
            message: "This draft started from a version whose inputs changed.",
            revision: 19,
          },
        },
        { status: 409 },
      );
    return new Promise<Response>(() => {});
  });
  await mount(
    <ModelCodeWorkbench
      model={{ id: "model-1", name: "Events" } as ModelAsset}
      versions={[version]}
      runs={[]}
      capacity={{} as ModelComputeCapacity}
      onRunCreated={vi.fn()}
      onVersionBuilt={vi.fn()}
    />,
  );
  expect(host.querySelector('[role="alert"]')).toBeNull();
  expect(host.querySelector('[data-testid="model-source-start"]')).not.toBeNull();
  expect(host.textContent).toContain(
    "original training inputs changed after it was trained",
  );
  await click('[data-testid="start-from-version"]');
  expect(starts).toEqual([{ expected_revision: 19, version_id: version.id }]);
});

it("still reports other source failures with a retry", async () => {
  setApiFetchTransport(async () =>
    Response.json(
      { detail: { code: "model_content_unavailable", message: "Unavailable" } },
      { status: 403 },
    ),
  );
  await mount(
    <ModelCodeWorkbench
      model={{ id: "model-1", name: "Events" } as ModelAsset}
      versions={[version]}
      runs={[]}
      capacity={{} as ModelComputeCapacity}
      onRunCreated={vi.fn()}
      onVersionBuilt={vi.fn()}
    />,
  );
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("Retry");
  expect(host.querySelector('[data-testid="model-source-start"]')).toBeNull();
});
