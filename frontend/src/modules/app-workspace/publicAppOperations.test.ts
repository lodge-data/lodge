import { expect, it, vi } from "vitest";
import { createOperations } from "../../../../sdks/typescript/src/operations";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { createPublicAppDispatcher } from "./publicAppBridge";
import type { PublicAppOperationCredentials, PublicAppRoute, PublicAppViewing } from "./publicAppBridge";

const TOKEN = `exapp_${"a".repeat(48)}`;
const ENTITY = "00000000-0000-4000-8000-000000000101";
const TYPE = "00000000-0000-4000-8000-000000000102";
const RUN = "00000000-0000-4000-8000-000000000103";
const ROUTES: PublicAppRoute[] = [
  { method: "GET", path: "/ontology/entities/page" },
  // A live operation descriptor must win over a read with the same URL.
  { method: "GET", path: "/ontology/operation-runs" },
];
const OPERATIONS: PublicAppRoute[] = [
  { method: "GET", path: "/ontology/operation-types" },
  { method: "POST", path: "/ontology/operation-runs" },
  { method: "GET", path: "/ontology/operation-runs" },
  { method: "GET", path: "/ontology/operation-runs/{run_id}" },
  { method: "GET", path: "/ontology/operation-runs/{run_id}/events" },
  ...["execute", "approve", "cancel", "request-revision"].map((action) => ({ method: "POST", path: `/ontology/operation-runs/{run_id}/${action}` })),
  ...["parameters", "target-properties"].map((action) => ({ method: "PATCH", path: `/ontology/operation-runs/{run_id}/${action}` })),
];

function setup(responses: Record<string, unknown>, options: {
  operationCredentials?: PublicAppOperationCredentials | null;
  viewing?: PublicAppViewing;
} = {}) {
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "https://lodge.test");
    const route = url.pathname.replace(`/api/public-apps/${TOKEN}`, "");
    const key = `${init?.method ?? "GET"} ${route}`;
    if (!(key in responses)) throw new Error(`unexpected request: ${key}`);
    const response = responses[key];
    return response instanceof Response ? response.clone() : Response.json(response);
  });
  const refreshRead = vi.fn(async () => "reader-refreshed");
  const writer = options.operationCredentials === null ? undefined : options.operationCredentials ?? {
    acquire: vi.fn(async () => "lov_writer"), invalidate: vi.fn(),
  };
  const signIn = vi.fn();
  const approval = vi.fn();
  const dispatch = createPublicAppDispatcher({
    token: TOKEN, routes: ROUTES, operationRoutes: OPERATIONS, visitorId: null,
    credentials: { current: () => "publisher-reader", refresh: refreshRead },
    operationCredentials: writer, onSignInRequired: signIn,
    onOperationApprovalRequired: approval, fetchImpl: fetchImpl as typeof fetch,
    viewing: options.viewing,
  });
  const signal = new AbortController().signal;
  const call = (method: string, path: string, query: unknown = {}, body?: unknown, options?: { approval?: string }) =>
    dispatch({ type: "rpc", id: 1, method: "api", args: { method, path, query, body, ...options } }, signal);
  const operations = createOperations({
    get: (path, query) => call("GET", path, query),
    post: (path, query, body, options) => call("POST", path, query, body, options),
    patch: (path, query, body) => call("PATCH", path, query, body),
  }, CURRENT_PROJECT);
  return { call, operations, fetchImpl, writer, signIn, approval, refreshRead, dispatch };
}

it("runs the actual SDK discover/create/execute chain with the Lodge operation credential", async () => {
  const app = setup({
    "GET /ontology/operation-types": [{ id: TYPE, name: "dispatch", status: "active" }],
    "POST /ontology/operation-runs": { id: RUN, status: "approved" },
    [`POST /ontology/operation-runs/${RUN}/execute`]: { id: RUN, status: "succeeded" },
  });
  expect(await app.operations.applyOperation("dispatch", { targetEntityId: ENTITY })).toMatchObject({ status: "succeeded" });
  expect(app.fetchImpl.mock.calls.map(([, init]) => init?.method ?? "GET")).toEqual(["GET", "POST", "POST"]);
  for (const [input, init] of app.fetchImpl.mock.calls) {
    const url = new URL(String(input), "https://lodge.test");
    expect(url.searchParams.has("q")).toBe(false);
    expect(url.searchParams.has("project_id")).toBe(false);
    expect(init?.credentials).toBe("omit");
    expect(init?.cache).toBe("no-store");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer lov_writer");
  }
  expect(JSON.parse(String(app.fetchImpl.mock.calls[1][1]?.body))).toEqual({ operation_type_id: TYPE, target_entity_id: ENTITY, parameters: {}, execute: true });
  expect(app.refreshRead).not.toHaveBeenCalled();
});

it("uses the reader credential only for ordinary public reads", async () => {
  const app = setup({ "GET /ontology/entities/page": { items: [] } });
  await app.call("GET", "/ontology/entities/page");
  expect((app.fetchImpl.mock.calls[0][1]?.headers as Record<string, string>).Authorization).toBe("Bearer publisher-reader");
  expect(app.writer?.acquire).not.toHaveBeenCalled();
});

it("opens the native host review only for a host-reviewed pending creation", async () => {
  const app = setup({
    "GET /ontology/operation-types": [{ id: TYPE, name: "dispatch", status: "active" }],
    "POST /ontology/operation-runs": { id: RUN, status: "pending_approval" },
  });
  await app.operations.applyOperation("dispatch", { targetEntityId: ENTITY });
  expect(app.approval).toHaveBeenCalledExactlyOnceWith(RUN);
  await app.operations.applyOperation("dispatch", { targetEntityId: ENTITY, approval: "app" });
  expect(app.approval).toHaveBeenCalledTimes(1);
  expect(app.fetchImpl.mock.calls).toHaveLength(3);
  for (const [, init] of app.fetchImpl.mock.calls) expect(String(init?.body)).not.toContain('"approval"');
});

it.each([401, 403, 409, 429, 503])("does not retry or change a refused mutation (%i)", async (status) => {
  const app = setup({ "POST /ontology/operation-runs": Response.json({ detail: { code: "refused", message: "Not available" } }, { status }) });
  await expect(app.call("POST", "/ontology/operation-runs", {}, { operation_type_id: TYPE, target_entity_id: ENTITY })).rejects.toMatchObject({ status, code: "refused" });
  expect(app.fetchImpl).toHaveBeenCalledTimes(1);
  expect(app.refreshRead).not.toHaveBeenCalled();
  expect(app.writer?.invalidate).toHaveBeenCalledTimes(status === 401 ? 1 : 0);
});

it("cannot promote an IdP read token into writer authority", async () => {
  const app = setup({}, { operationCredentials: null });
  await expect(app.call("POST", "/ontology/operation-runs", {}, { target_entity_id: ENTITY })).rejects.toMatchObject({ status: 401, code: "sign_in_required" });
  expect(app.fetchImpl).not.toHaveBeenCalled();
  expect(app.signIn).toHaveBeenCalledOnce();
});

it("sends review edits, versions and status reads through the declared operation transport", async () => {
  const app = setup({
    [`PATCH /ontology/operation-runs/${RUN}/parameters`]: { id: RUN, status: "pending_approval" },
    [`PATCH /ontology/operation-runs/${RUN}/target-properties`]: { id: RUN, status: "pending_approval" },
    [`POST /ontology/operation-runs/${RUN}/approve`]: { id: RUN, status: "pending_approval" },
    [`POST /ontology/operation-runs/${RUN}/cancel`]: { id: RUN, status: "cancelled" },
    [`POST /ontology/operation-runs/${RUN}/request-revision`]: { id: RUN, status: "cancelled" },
    "GET /ontology/operation-runs": [],
    [`GET /ontology/operation-runs/${RUN}/events`]: [],
  });
  await app.operations.updateOperationRunParameters(RUN, { subject: "Changed" });
  await app.operations.updateOperationRunTargetProperties(RUN, { subject: "Changed" });
  await app.operations.approveOperationRun(RUN, { expectedVersion: "abcd" });
  await app.operations.rejectOperationRun(RUN);
  await app.operations.requestOperationRunRevision(RUN);
  await app.operations.listOperationRuns();
  await app.operations.getOperationRunEvents(RUN);
  expect(app.fetchImpl).toHaveBeenCalledTimes(7);
  expect(JSON.parse(String(app.fetchImpl.mock.calls[2][1]?.body))).toEqual({ expected_version: "abcd" });
});

it("opens normal review for an already pending run or a refused held-output decision", async () => {
  const app = setup({
    "POST /ontology/operation-runs": Response.json({ detail: { code: "operation_run_already_open", existing_run: { id: RUN, status: "pending_approval" } } }, { status: 409 }),
    [`POST /ontology/operation-runs/${RUN}/approve`]: Response.json({ detail: "A reviewer decides it in Lodge's approvals" }, { status: 403 }),
  });
  await expect(app.call("POST", "/ontology/operation-runs", {}, { target_entity_id: ENTITY })).rejects.toMatchObject({ status: 409 });
  expect(app.approval).toHaveBeenLastCalledWith(RUN);
  await expect(app.operations.approveOperationRun(RUN)).rejects.toMatchObject({ status: 403 });
  expect(app.approval).toHaveBeenCalledTimes(2);
  expect(app.fetchImpl).toHaveBeenCalledTimes(2);
});

it.each([{ source_refs: [] }, { proposed_by_kind: "user" }])("refuses server-owned creation fields %j", async (field) => {
  const app = setup({});
  await expect(app.call("POST", "/ontology/operation-runs", {}, { target_entity_id: ENTITY, ...field })).rejects.toThrow("api body may not set");
  expect(app.fetchImpl).not.toHaveBeenCalled();
});

it("does not send an obsolete operation after its credential exchange settles", async () => {
  let release!: (value: string) => void;
  const app = setup({}, { operationCredentials: { acquire: () => new Promise((resolve) => { release = resolve; }), invalidate: vi.fn() } });
  const controller = new AbortController();
  const pending = app.dispatch({ type: "rpc", id: 1, method: "api", args: { method: "POST", path: "/ontology/operation-runs", body: {} } }, controller.signal);
  controller.abort();
  release("lov_writer");
  await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  expect(app.fetchImpl).not.toHaveBeenCalled();
});

it("reads as the viewed person and refuses every action while an administrator views as them", async () => {
  const viewing = { headers: { "X-Lodge-View-As": "lva_secret" }, readOnlyMessage: "You are viewing as Pat, so you cannot change anything." };
  const app = setup({ "GET /ontology/entities/page": { items: [] } }, { viewing });

  await app.call("GET", "/ontology/entities/page", { limit: 5 });
  await expect(app.operations.applyOperation("dispatch", { targetEntityId: ENTITY })).rejects.toThrow(viewing.readOnlyMessage);

  expect(app.fetchImpl).toHaveBeenCalledTimes(1);
  expect((app.fetchImpl.mock.calls[0][1]?.headers as Record<string, string>)["X-Lodge-View-As"]).toBe("lva_secret");
  expect(app.writer?.acquire).not.toHaveBeenCalled();
  expect(app.signIn).not.toHaveBeenCalled();
});
