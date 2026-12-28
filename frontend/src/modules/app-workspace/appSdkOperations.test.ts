import { describe, expect, it } from "vitest";

import { createOperations } from "../../../../sdks/typescript/src/operations";

/**
 * The operation orchestration used to live in a host bridge, so it was
 * tested by driving the RPC port. It now lives in the shared module that
 * runs both inside App Workspace and in an external app, so it is tested
 * here against a stub transport: this is the code both environments execute,
 * and a fake transport exercises it without either one.
 */
function stubTransport(responses: Record<string, unknown>) {
  const calls: Array<{
    verb: string;
    path: string;
    query: unknown;
    body?: unknown;
    options?: unknown;
  }> = [];
  const answer = (verb: string, path: string) => {
    const key = `${verb} ${path}`;
    if (!(key in responses)) throw new Error(`unexpected request: ${key}`);
    const value = responses[key];
    if (value instanceof Error) return Promise.reject(value);
    return Promise.resolve(value);
  };
  return {
    calls,
    transport: {
      get: (path: string, query: unknown) => {
        calls.push({ verb: "GET", path, query });
        return answer("GET", path);
      },
      post: (path: string, query: unknown, body: unknown, options?: unknown) => {
        calls.push({ verb: "POST", path, query, body, options });
        return answer("POST", path);
      },
      patch: (path: string, query: unknown, body: unknown) => {
        calls.push({ verb: "PATCH", path, query, body });
        return answer("PATCH", path);
      },
    },
  };
}

const PROJECT = "00000000-0000-4000-8000-000000000100";
const ENTITY = "00000000-0000-4000-8000-000000000101";
const TYPE_ID = "00000000-0000-4000-8000-000000000102";
const RUN_ID = "00000000-0000-4000-8000-000000000103";

describe("shared operations module", () => {
  it("scopes every read to the caller's project", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [],
    });
    await createOperations(transport, PROJECT).listOperationTypes({
      targetEntityType: "Vessel",
      includeArchived: true,
    });
    expect(calls[0]?.query).toMatchObject({
      project_id: PROJECT,
      target_entity_type: "Vessel",
      include_archived: true,
    });
  });

  it("resolves a stable action name and executes only an auto-approved run", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "active" },
      ],
      "POST /ontology/operation-runs": {
        id: RUN_ID,
        status: "approved",
      },
      [`POST /ontology/operation-runs/${RUN_ID}/execute`]: {
        id: RUN_ID,
        status: "succeeded",
      },
    });

    const run = await createOperations(transport, PROJECT).applyOperation(
      "dispatch",
      { targetEntityId: ENTITY, parameters: { berth: 4 } },
    );

    expect(run).toMatchObject({ id: RUN_ID, status: "succeeded" });
    expect(calls.map((call) => `${call.verb} ${call.path}`)).toEqual([
      "GET /ontology/operation-types",
      "POST /ontology/operation-runs",
      `POST /ontology/operation-runs/${RUN_ID}/execute`,
    ]);
    // proposed_by_kind and source_refs are the server's to decide, so the
    // module does not send them and the host rejects them if an app does.
    expect(calls[1]?.body).toEqual({
      operation_type_id: TYPE_ID,
      target_entity_id: ENTITY,
      parameters: { berth: 4 },
      execute: true,
    });
  });

  it("executes on creation in one request and reuses the listed types", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "active" },
      ],
      "POST /ontology/operation-runs": { id: RUN_ID, status: "succeeded" },
    });
    const operations = createOperations(transport, PROJECT);

    await operations.applyOperation("dispatch", { targetEntityId: ENTITY });
    const run = await operations.applyOperation("dispatch", {
      targetEntityId: ENTITY,
    });

    expect(run).toMatchObject({ status: "succeeded" });
    expect(calls.map((call) => `${call.verb} ${call.path}`)).toEqual([
      "GET /ontology/operation-types",
      "POST /ontology/operation-runs",
      "POST /ontology/operation-runs",
    ]);
  });

  it("returns approval-gated runs without attempting to execute them", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "active" },
      ],
      "POST /ontology/operation-runs": {
        id: RUN_ID,
        status: "pending_approval",
      },
    });

    const run = await createOperations(transport, PROJECT).applyOperation(
      "dispatch",
      { targetEntityId: ENTITY },
    );

    expect(run).toMatchObject({ status: "pending_approval" });
    expect(
      calls.some((call) => call.path.endsWith("/execute")),
    ).toBe(false);
  });

  it("refuses an archived operation type rather than letting the server fail late", async () => {
    const { transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "archived" },
      ],
    });
    await expect(
      createOperations(transport, PROJECT).applyOperation("dispatch", {
        targetEntityId: ENTITY,
      }),
    ).rejects.toThrow("Operation type not found: dispatch");
  });

  it("rejects unknown options and a non-UUID target before spending a request", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "active" },
      ],
    });
    const operations = createOperations(transport, PROJECT);

    await expect(
      operations.applyOperation("dispatch", {
        targetEntityId: ENTITY,
        projectId: "project-2",
      } as never),
    ).rejects.toThrow("Unknown applyOperation option: projectId");

    await expect(
      operations.applyOperation("dispatch", { targetEntityId: "nope" }),
    ).rejects.toThrow("targetEntityId must be a UUID.");

    expect(
      calls.some((call) => call.path === "/ontology/operation-runs"),
    ).toBe(false);
  });

  it("reads one entity's run history under the caller's project", async () => {
    const { calls, transport } = stubTransport({
      [`GET /ontology/entities/${ENTITY}/operations`]: { runs: [] },
    });
    await createOperations(transport, PROJECT).getEntityOperations(ENTITY);

    // The route enforces project_id, so one scoped read is enough: an entity
    // id from another project reads as not found server-side.
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({
      path: `/ontology/entities/${ENTITY}/operations`,
      query: { project_id: PROJECT },
    });
  });

  it("updates a pending run's parameters and target properties by PATCH", async () => {
    const { calls, transport } = stubTransport({
      [`PATCH /ontology/operation-runs/${RUN_ID}/parameters`]: {
        id: RUN_ID,
        status: "pending_approval",
      },
      [`PATCH /ontology/operation-runs/${RUN_ID}/target-properties`]: {
        id: RUN_ID,
        status: "pending_approval",
      },
    });
    const operations = createOperations(transport, PROJECT);

    await operations.updateOperationRunParameters(RUN_ID, { berth: 5 });
    await operations.updateOperationRunTargetProperties(RUN_ID, {
      status: "docked",
    });

    expect(calls[0]).toMatchObject({
      verb: "PATCH",
      query: { project_id: PROJECT },
      body: { parameters: { berth: 5 } },
    });
    expect(calls[1]).toMatchObject({
      verb: "PATCH",
      body: { properties: { status: "docked" } },
    });
  });

  it("tells the transport when the app presents the approval itself", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-types": [
        { id: TYPE_ID, name: "dispatch", status: "active" },
      ],
      "POST /ontology/operation-runs": { id: RUN_ID, status: "pending_approval" },
    });
    const operations = createOperations(transport, PROJECT);

    await operations.applyOperation("dispatch", {
      targetEntityId: ENTITY,
      approval: "app",
    });
    await operations.applyOperation("dispatch", { targetEntityId: ENTITY });

    const creations = calls.filter((call) => call.verb === "POST");
    expect(creations[0]?.options).toEqual({ approval: "app" });
    // The default leaves the host dialog in charge, as before.
    expect(creations[1]?.options).toBeUndefined();
    // The hint is for the host, never part of the request body.
    expect(creations[0]?.body).not.toHaveProperty("approval");
    await expect(
      operations.applyOperation("dispatch", {
        targetEntityId: ENTITY,
        approval: "auto" as never,
      }),
    ).rejects.toThrow('approval must be "host" or "app".');
  });

  it("approves then executes, and stops at approval when asked", async () => {
    const { calls, transport } = stubTransport({
      [`POST /ontology/operation-runs/${RUN_ID}/approve`]: {
        id: RUN_ID,
        status: "approved",
      },
      [`POST /ontology/operation-runs/${RUN_ID}/execute`]: {
        id: RUN_ID,
        status: "succeeded",
      },
    });
    const operations = createOperations(transport, PROJECT);

    const executed = await operations.approveOperationRun(RUN_ID);
    const held = await operations.approveOperationRun(RUN_ID, {
      execute: false,
    });

    expect(executed).toMatchObject({ status: "succeeded" });
    expect(held).toMatchObject({ status: "approved" });
    expect(calls.map((call) => call.path)).toEqual([
      `/ontology/operation-runs/${RUN_ID}/approve`,
      `/ontology/operation-runs/${RUN_ID}/execute`,
      `/ontology/operation-runs/${RUN_ID}/approve`,
    ]);
    for (const call of calls) {
      expect(call.query).toEqual({ project_id: PROJECT });
    }
  });

  it("does not execute a run the approval left in another state", async () => {
    const { calls, transport } = stubTransport({
      [`POST /ontology/operation-runs/${RUN_ID}/approve`]: {
        id: RUN_ID,
        status: "pending_approval",
      },
    });
    const run = await createOperations(transport, PROJECT).approveOperationRun(
      RUN_ID,
    );
    expect(run).toMatchObject({ status: "pending_approval" });
    expect(calls).toHaveLength(1);
  });

  it("rejects, requests revision, lists, and reads events under the project", async () => {
    const { calls, transport } = stubTransport({
      [`POST /ontology/operation-runs/${RUN_ID}/cancel`]: {
        id: RUN_ID,
        status: "cancelled",
      },
      [`POST /ontology/operation-runs/${RUN_ID}/request-revision`]: {
        id: RUN_ID,
        status: "cancelled",
      },
      "GET /ontology/operation-runs": [{ id: RUN_ID, status: "pending_approval" }],
      [`GET /ontology/operation-runs/${RUN_ID}/events`]: [
        { id: "e1", kind: "created", payload: {}, created_at: "t" },
      ],
    });
    const operations = createOperations(transport, PROJECT);

    await operations.rejectOperationRun(RUN_ID);
    await operations.requestOperationRunRevision(RUN_ID);
    const pending = await operations.listOperationRuns({
      status: "pending_approval",
      targetEntityId: ENTITY,
      limit: 20,
    });
    const events = await operations.getOperationRunEvents(RUN_ID);

    expect(pending).toHaveLength(1);
    expect(events[0]).toMatchObject({ kind: "created" });
    expect(calls[2]?.query).toEqual({
      project_id: PROJECT,
      status: "pending_approval",
      target_entity_id: ENTITY,
      limit: 20,
    });
    await expect(operations.rejectOperationRun("nope")).rejects.toThrow(
      "runId must be a UUID.",
    );
    await expect(operations.listOperationRuns({ limit: 0 })).rejects.toThrow(
      "limit must be an integer from 1 to 500.",
    );
  });

  it("lists a whole review queue and approves at the version it read", async () => {
    const { calls, transport } = stubTransport({
      "GET /ontology/operation-runs": [
        { id: RUN_ID, status: "pending_approval", review_version: "ab12" },
      ],
      [`POST /ontology/operation-runs/${RUN_ID}/approve`]: {
        id: RUN_ID,
        status: "approved",
      },
    });
    const operations = createOperations(transport, PROJECT);

    const [pending] = await operations.listOperationRuns({
      status: ["pending_approval", "pending_output_review"],
    });
    await operations.approveOperationRun(RUN_ID, {
      execute: false,
      expectedVersion: pending?.review_version as string,
    });

    expect(calls[0]?.query).toEqual({
      project_id: PROJECT,
      status: "pending_approval,pending_output_review",
    });
    expect(calls[1]?.body).toEqual({ expected_version: "ab12" });
    await expect(
      operations.approveOperationRun(RUN_ID, { expectedVersion: "x y" }),
    ).rejects.toThrow("expectedVersion must be a run's review_version.");
    await expect(
      operations.listOperationRuns({ status: ["pending_approval", "a,b"] }),
    ).rejects.toThrow("status must be a run status");
    await expect(operations.listOperationRuns({ status: [] })).rejects.toThrow(
      "status must be a run status",
    );
  });

  it("requires exactly one of name or id", async () => {
    const { transport } = stubTransport({ "GET /ontology/operation-types": [] });
    const operations = createOperations(transport, PROJECT);
    await expect(
      operations.applyOperation(undefined as never, {
        targetEntityId: ENTITY,
      }),
    ).rejects.toThrow("Provide exactly one of operationTypeName or operationTypeId.");
  });

  describe("saves", () => {
    const OTHER = "00000000-0000-4000-8000-000000000104";
    type Post = {
      target: string;
      key: string;
      answer: (value: unknown) => void;
      fail: (error: Error) => void;
    };
    function heldTransport() {
      const posts: Post[] = [];
      return {
        posts,
        operations: createOperations(
          {
            get: async () => [{ id: TYPE_ID, name: "move", status: "active" }],
            post: (
              _path: string,
              _query: unknown,
              body: unknown,
              options?: { idempotencyKey?: string },
            ) =>
              new Promise((answer, fail) => {
                posts.push({
                  target: (body as { target_entity_id: string }).target_entity_id,
                  key: String(options?.idempotencyKey),
                  answer,
                  fail,
                });
              }),
            patch: async () => null,
            timesOut: true,
          } as unknown as Parameters<typeof createOperations>[0],
          PROJECT,
        ),
      };
    }
    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
    const done = { id: RUN_ID, status: "succeeded" };
    const timeout = () => new Error("Lodge data request timed out.");

    it("reach Lodge in order for one record, and at once for different records", async () => {
      const { posts, operations } = heldTransport();
      const first = operations.applyOperation("move", { targetEntityId: ENTITY });
      const back = operations.applyOperation("move", { targetEntityId: ENTITY });
      const other = operations.applyOperation("move", { targetEntityId: OTHER });
      await settle();
      expect(posts.map((post) => post.target)).toEqual([ENTITY, OTHER]);

      posts[0]?.fail(new Error("refused"));
      await expect(first).rejects.toThrow("refused");
      await settle();
      expect(posts.map((post) => post.target)).toEqual([ENTITY, OTHER, ENTITY]);
      posts[1]?.answer(done);
      posts[2]?.answer(done);
      await expect(Promise.all([back, other])).resolves.toHaveLength(2);
    });

    it("that time out are asked about again with the same key, not reported as failed", async () => {
      const { posts, operations } = heldTransport();
      const save = operations.applyOperation("move", { targetEntityId: ENTITY });
      await settle();
      posts[0]?.fail(timeout());
      await settle();
      expect(posts).toHaveLength(2);
      expect(posts[1]?.key).toBe(posts[0]?.key);
      // The first request is still executing it, so it is not executed again.
      posts[1]?.answer({ id: RUN_ID, status: "approved" });
      await expect(save).resolves.toMatchObject({ status: "approved" });
      expect(posts).toHaveLength(2);
    });

    it("give up after three more timeouts", async () => {
      const { posts, operations } = heldTransport();
      const save = operations.applyOperation("move", { targetEntityId: ENTITY });
      save.catch(() => {});
      for (let request = 0; request < 4; request += 1) {
        await settle();
        posts[request]?.fail(timeout());
      }
      await expect(save).rejects.toThrow("timed out");
      expect(posts).toHaveLength(4);
    });
  });
});
