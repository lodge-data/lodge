// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type { ModelAsset, ModelDeployment, ModelServingProfile } from "./api";
import { ModelInferenceTester } from "./ModelInferenceTester";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.createElement("div");
const model = {
  id: "model",
  input_schema: { columns: [{ name: "text", type: "string" }] },
} as ModelAsset;
const deployment = {
  id: "deployment",
  status: "ready",
  channel: "production",
  serving_profile_id: "m3",
} as ModelDeployment;
const profile = {
  id: "m3",
  runtime_kind: "lodge_m3_resolver",
} as ModelServingProfile;
let root: ReturnType<typeof createRoot>;
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiFetchTransport(null);
  vi.useRealTimers();
  sessionStorage.clear();
});

it("keeps a visible elapsed wait, separates startup from prediction, and exposes failure", async () => {
  vi.useFakeTimers();
  document.body.append(host);
  root = createRoot(host);
  let complete!: (response: Response) => void;
  setApiFetchTransport(
    (_url, init) =>
      init?.method === "POST" ? new Promise<Response>((resolve) => {
        complete = resolve;
      }) : Promise.resolve(Response.json({ ...running, request_id: "current" })),
  );
  await act(async () =>
    root.render(
      <ModelInferenceTester
        model={model}
        deployments={[deployment]}
        profiles={[profile]}
      />,
    ),
  );
  expect(host.textContent).toContain("around 10 minutes");
  await act(async () => {
    host
      .querySelector("form")!
      .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
  await act(async () => {
    vi.advanceTimersByTime(65_000);
  });
  expect(host.textContent).toContain("1m 5s elapsed");
  expect(host.textContent).not.toContain("Model is warming");
  await act(async () => {
    complete(
      Response.json({
        predictions: [{ outcome: "same_entity" }],
        telemetry: { model_load_ms: 576_000, inference_ms: 6_300 },
        accrued_cost_microusd: 1000,
      }),
    );
  });
  expect(host.textContent).not.toContain("elapsed");
  expect(host.textContent).toContain("Last model startup: 9m 36s");
  expect(host.textContent).toContain("Prediction time: 6.3s");
  await act(async () => {
    host
      .querySelector("form")!
      .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
  expect(host.textContent).not.toContain("same_entity");
  await act(async () => {
    complete(
      Response.json({ detail: "Model request timed out" }, { status: 422 }),
    );
  });
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "Model request timed out",
  );
  expect(host.textContent).not.toContain("elapsed");
});

const running = {
  request_id: "current", deployment_id: "deployment", phase: "running_local",
  status: "running", route: "self_hosted", cancel_requested: false,
  error_code: null, error_message: null,
};

async function renderTester() {
  vi.useFakeTimers();
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<ModelInferenceTester model={model} deployments={[deployment]} profiles={[profile]} />));
}

async function submit() {
  await act(async () => { host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
}

it("sends an extraction instruction and the complete document as structured messages", async () => {
  let submitted: unknown;
  setApiFetchTransport((_url, init) => {
    if (init?.method === "POST") {
      submitted = JSON.parse(String(init.body));
      return Promise.resolve(Response.json({ predictions: [{ content: '{"records":[{"name":"Alice","evidence":"complete"}]}' }], telemetry: {}, accrued_cost_microusd: 0 }));
    }
    return Promise.resolve(Response.json(running));
  });
  document.body.append(host);
  root = createRoot(host);
  const extractor = { ...model, release_policy: { entity_extractor: { enabled: true } } } as ModelAsset;
  await act(async () => root.render(<ModelInferenceTester model={extractor} deployments={[deployment]} />));
  const fields = host.querySelectorAll("textarea");
  const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
  await act(async () => {
    setValue.call(fields[0], "Find all entities");
    fields[0].dispatchEvent(new Event("input", { bubbles: true }));
    setValue.call(fields[1], "  Alice\nmeets Bob.  ");
    fields[1].dispatchEvent(new Event("input", { bubbles: true }));
  });
  await submit();
  expect(submitted).toEqual({ rows: [{ messages: [
    { role: "system", content: "Find all entities" },
    { role: "user", content: "  Alice\nmeets Bob.  " },
  ] }] });
  expect(host.textContent).not.toContain("Add row");
  expect(host.textContent).toContain("name: Alice");
  expect(host.textContent).toContain("evidence: complete");
  expect(host.textContent).not.toContain('{"records"');
});

it("cancels only the request resolved from this submission's exact idempotency key", async () => {
  let postedKey: string | null = null;
  let complete!: (value: Response) => void;
  const cancelled: string[] = [];
  setApiFetchTransport((url, init) => {
    const path = String(url);
    if (path.endsWith("/infer")) {
      postedKey = new Headers(init?.headers).get("Idempotency-Key");
      return new Promise<Response>((resolve) => { complete = resolve; });
    }
    if (path.endsWith("/cancel")) {
      cancelled.push(path);
      return Promise.resolve(Response.json({ ...running, phase: "cancelled", status: "failed", error_code: "inference_cancelled" }));
    }
    expect(path).toContain(`/by-key/${postedKey}`);
    return Promise.resolve(Response.json(running));
  });
  await renderTester();
  await submit();
  expect(host.textContent).toContain("Running on tenant runner");
  await act(async () => (host.querySelector('[aria-label="Cancel prediction"]') as HTMLButtonElement).click());
  expect(cancelled).toEqual(["/model-inference-requests/current/cancel"]);
  expect(host.textContent).toContain("Prediction cancelled");
  expect(sessionStorage.getItem("lodge-model-inference:model")).toBeNull();
  await act(async () => complete(Response.json({ predictions: [{ outcome: "late result" }], telemetry: {}, accrued_cost_microusd: 0 })));
  expect(host.textContent).not.toContain("late result");
  expect(host.textContent).toContain("Prediction cancelled");
});

it("recovers the sealed result after a gateway timeout without resubmitting inference", async () => {
  let posts = 0;
  let finished = false;
  setApiFetchTransport((url) => {
    const path = String(url);
    if (path.endsWith("/infer")) {
      posts += 1;
      return Promise.resolve(Response.json({ detail: "Gateway timeout" }, { status: 504 }));
    }
    if (path.endsWith("/result")) return Promise.resolve(Response.json({ predictions: [{ outcome: "same_entity" }], telemetry: {}, accrued_cost_microusd: 0 }));
    return Promise.resolve(Response.json({ ...running, phase: finished ? "succeeded" : "running_azure", fallback_reason: "runner_busy" }));
  });
  await renderTester();
  await submit();
  expect(host.textContent).toContain("Running on Azure after local runner was unavailable");
  finished = true;
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(posts).toBe(1);
  expect(host.textContent).toContain("same_entity");
  expect(host.textContent).not.toContain("Gateway timeout");
});

it("resumes progress and cancellation after a refresh using saved request metadata", async () => {
  sessionStorage.setItem("lodge-model-inference:model", JSON.stringify({ deploymentId: "deployment", key: "saved-key", startedAt: Date.now() }));
  const paths: string[] = [];
  setApiFetchTransport((url) => {
    const path = String(url);
    paths.push(path);
    return Promise.resolve(Response.json(path.endsWith("/cancel") ? { ...running, phase: "cancelled", error_code: "inference_cancelled" } : running));
  });
  await renderTester();
  expect(host.textContent).toContain("Running on tenant runner");
  expect(paths[0]).toContain("/by-key/saved-key");
  await act(async () => (host.querySelector('[aria-label="Cancel prediction"]') as HTMLButtonElement).click());
  expect(paths).toContain("/model-inference-requests/current/cancel");
  expect(paths.some((path) => path.endsWith("/infer"))).toBe(false);
});
