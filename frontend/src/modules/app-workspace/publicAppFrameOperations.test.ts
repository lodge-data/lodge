import { afterEach, expect, it, vi } from "vitest";
import { apiFetch, setApiFetchTransport } from "@/api/client";
import { createPublicAppTransport, publicFrameFetch } from "./publicAppBridge";

const TOKEN = `exapp_${"e".repeat(48)}`;
const RUN = "00000000-0000-4000-8000-000000000103";
const OPERATIONS = [
  { method: "GET", path: "/ontology/operation-types" },
  { method: "GET", path: "/ontology/operation-runs" },
  { method: "POST", path: "/ontology/operation-runs" },
  { method: "POST", path: "/ontology/operation-runs/{run_id}/execute" },
  { method: "POST", path: "/ontology/operation-runs/{run_id}/approve" },
  { method: "PATCH", path: "/ontology/operation-runs/{run_id}/parameters" },
];
function setup(responses: Response[], signedIn = true) {
  const fetchImpl = vi.fn<typeof fetch>(async () => {
    const response = responses.shift();
    if (!response) throw new Error("unexpected repeated request");
    return response;
  });
  const review = vi.fn();
  const signIn = vi.fn();
  const invalidate = vi.fn();
  const refreshReader = vi.fn();
  const transport = createPublicAppTransport({
    token: TOKEN, visitorId: null, routes: [{ method: "GET", path: "/ontology/operation-runs" }],
    operationRoutes: OPERATIONS,
    credentials: { current: () => "idp_reader", refresh: refreshReader },
    operationCredentials: { acquire: async () => signedIn ? "lov_writer" : null, invalidate },
    onOperationApprovalRequired: review, onSignInRequired: signIn, fetchImpl,
  });
  const frame = publicFrameFetch(transport);
  setApiFetchTransport((path, init) => frame(path, {
    method: init.method ?? "GET", headers: [...new Headers(init.headers).entries()],
    body: typeof init.body === "string" ? init.body : null,
  }, init.signal ?? new AbortController().signal));
  return { fetchImpl, review, signIn, invalidate, refreshReader };
}
afterEach(() => { setApiFetchTransport(null); vi.unstubAllGlobals(); });

it("routes the installed frame's discover/create/execute/edit without q, replay or iframe authority headers", async () => {
  const app = setup([Response.json([]), Response.json({ id: RUN, status: "approved" }), Response.json({ id: RUN, status: "succeeded" }), Response.json({ id: RUN })]);
  const native = vi.fn(); vi.stubGlobal("fetch", native);
  const headers = { Authorization: "Bearer iframe-forgery", "X-Tenant-Id": "foreign", "X-Lodge-Branch-Id": "branch", "X-Lodge-Project-Id": "foreign" };
  await apiFetch("/ontology/operation-types?project_id=foreign", { headers });
  await apiFetch("/ontology/operation-runs?project_id=foreign", { method: "POST", headers, body: JSON.stringify({ parameters: {} }) });
  await apiFetch(`/ontology/operation-runs/${RUN}/execute`, { method: "POST", body: "{}" });
  await apiFetch(`/ontology/operation-runs/${RUN}/parameters`, { method: "PATCH", body: '{"parameters":{"note":"Changed"}}' });
  expect(app.fetchImpl.mock.calls.map(([, init]) => init?.method)).toEqual(["GET", "POST", "POST", "PATCH"]);
  for (const [input, init] of app.fetchImpl.mock.calls) {
    const url = new URL(String(input), "https://lodge.test");
    expect(url.pathname).toMatch(new RegExp(`^/api/public-apps/${TOKEN}/ontology/`));
    expect([...url.searchParams.keys()]).not.toContain("project_id");
    expect(url.searchParams.has("q")).toBe(false);
    const sent = new Headers(init?.headers);
    expect(sent.get("authorization")).toBe("Bearer lov_writer");
    for (const name of ["x-tenant-id", "x-lodge-project-id", "x-lodge-branch-id"]) expect(sent.has(name)).toBe(false);
    expect(init).toMatchObject({ cache: "no-store", credentials: "omit" });
  }
  expect(app.fetchImpl.mock.calls[1][1]?.body).toBe('{"parameters":{}}');
  expect(app.fetchImpl.mock.calls[3][1]?.body).toBe('{"parameters":{"note":"Changed"}}');
  expect(native).not.toHaveBeenCalled();
});

it.each([401, 404, 409, 429, 503])("never retries a frame operation refusal %i", async (status) => {
  const app = setup([Response.json({ detail: "Not available" }, { status, headers: { "Retry-After": "0" } })]);
  const native = vi.fn(); vi.stubGlobal("fetch", native);
  await expect(apiFetch(`/ontology/operation-runs/${RUN}/approve`, { method: "POST", body: "{}" })).rejects.toMatchObject({ status });
  expect(app.fetchImpl).toHaveBeenCalledTimes(1);
  expect(app.refreshReader).not.toHaveBeenCalled();
  expect(native).not.toHaveBeenCalled();
  expect(app.review).toHaveBeenCalledTimes([404, 409].includes(status) ? 1 : 0);
});

it("asks the same parent native-review callback for pending frame proposals", async () => {
  const app = setup([Response.json({ id: RUN, status: "pending_output_review" })]);
  expect(await apiFetch("/ontology/operation-runs", { method: "POST", body: "{}" })).toMatchObject({ id: RUN });
  expect(app.review).toHaveBeenCalledExactlyOnceWith(RUN);
});

it("does not retain settled no-store operation reads in the inner API client", async () => {
  const app = setup([Response.json([{ version: 1 }]), Response.json([{ version: 2 }])]);
  expect(await apiFetch("/ontology/operation-runs")).toEqual([{ version: 1 }]);
  expect(await apiFetch("/ontology/operation-runs")).toEqual([{ version: 2 }]);
  expect(app.fetchImpl).toHaveBeenCalledTimes(2);
  expect(app.fetchImpl.mock.calls.every(([, init]) => init?.cache === "no-store")).toBe(true);
});

it("never substitutes a reader token or cookies when the native Lodge identity is absent", async () => {
  const app = setup([], false);
  const native = vi.fn(); vi.stubGlobal("fetch", native);
  await expect(apiFetch("/ontology/operation-runs", { method: "POST", body: "{}" })).rejects.toMatchObject({ status: 401 });
  expect(app.signIn).toHaveBeenCalledOnce();
  expect(app.fetchImpl).not.toHaveBeenCalled();
  expect(native).not.toHaveBeenCalled();
});
