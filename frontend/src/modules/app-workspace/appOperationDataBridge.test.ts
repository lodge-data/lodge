import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import { attachAppDataBridge } from "./appDataBridge";

/**
 * Host-side behavior for operation writes.
 *
 * The orchestration these used to drive (resolving a type name, deciding
 * whether to execute) now lives in the shared SDK module and is covered in
 * appSdkOperations.test.ts. What remains here is what only the host can do:
 * pin the project, refuse an override, cap the payload, and carry a server
 * refusal back to app code with its structure intact.
 */
function request(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

const RUN_ID = "00000000-0000-4000-8000-000000000030";
const TARGET_ID = "00000000-0000-4000-8000-000000000020";
const TYPE_ID = "00000000-0000-4000-8000-000000000010";

describe("app operation data bridge", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
  });

  it("returns an actionable duplicate-run conflict without reporting a preview failure", async () => {
    // The host verifies the operation type belongs to this project before it
    // forwards the write, so that read is answered first.
    apiFetch.mockImplementation((path: string) => {
      if (path.startsWith("/ontology/operation-types?")) {
        return Promise.resolve([
          { id: TYPE_ID, name: "review_message", status: "active" },
        ]);
      }
      return Promise.reject({
        status: 409,
        message: '{"code":"operation_run_already_open"}',
        rawDetail: {
          code: "operation_run_already_open",
          message:
            "An open run of this operation already exists for the target.",
          existing_run: { id: RUN_ID, status: "pending_approval" },
        },
      });
    });
    const onEvent = vi.fn();
    const onOperationApprovalRequired = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent,
        onOperationApprovalRequired,
      }),
    );

    const response = await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        query: {},
        body: {
          operation_type_id: TYPE_ID,
          target_entity_id: TARGET_ID,
          parameters: { message: "Edit" },
        },
      },
    });

    expect(response).toMatchObject({
      error: {
        code: "operation_run_already_open",
        status: 409,
        message: "An open run of this operation already exists for the target.",
        details: {
          existingRun: { id: RUN_ID, status: "pending_approval" },
        },
      },
    });
    // A 409 is the server correctly refusing something the app asked for.
    // The app renders it; the operator is not shown a preview error banner.
    expect(onEvent).not.toHaveBeenCalled();
    expect(onOperationApprovalRequired).toHaveBeenCalledWith(RUN_ID);
  });

  it("opens host review when an app creates a pending run", async () => {
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "pending_approval" });
    const onOperationApprovalRequired = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        onOperationApprovalRequired,
      }),
    );

    const response = await request(channel.port2, {
      type: "rpc",
      id: 10,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        query: {},
        body: { operation_type_id: TYPE_ID, target_entity_id: TARGET_ID },
      },
    });

    expect(response).toMatchObject({
      result: { id: RUN_ID, status: "pending_approval" },
    });
    expect(onOperationApprovalRequired).toHaveBeenCalledOnce();
    expect(onOperationApprovalRequired).toHaveBeenCalledWith(RUN_ID);
  });

  it("leaves the decision to an app that presents its own approval", async () => {
    const onOperationApprovalRequired = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        onOperationApprovalRequired,
      }),
    );
    const create = {
      method: "POST",
      path: "/ontology/operation-runs",
      query: {},
      body: { operation_type_id: TYPE_ID, target_entity_id: TARGET_ID },
      approval: "app",
    };

    apiFetch.mockResolvedValueOnce({ id: RUN_ID, status: "pending_approval" });
    const created = await request(channel.port2, {
      type: "rpc",
      id: 30,
      method: "api",
      args: create,
    });
    expect(created).toMatchObject({
      result: { id: RUN_ID, status: "pending_approval" },
    });
    // The hint stays in the host: the server sees the ordinary creation.
    expect(apiFetch).toHaveBeenCalledWith(
      "/ontology/operation-runs?project_id=project-1",
      expect.objectContaining({
        body: JSON.stringify(create.body),
      }),
    );

    // The duplicate path points at an open run the app will also present.
    apiFetch.mockRejectedValueOnce({
      status: 409,
      message: "conflict",
      rawDetail: {
        code: "operation_run_already_open",
        message: "An open run already exists.",
        existing_run: { id: RUN_ID, status: "pending_approval" },
      },
    });
    const duplicate = await request(channel.port2, {
      type: "rpc",
      id: 31,
      method: "api",
      args: create,
    });
    expect(duplicate).toMatchObject({
      error: { details: { existingRun: { id: RUN_ID } } },
    });

    expect(onOperationApprovalRequired).not.toHaveBeenCalled();
  });

  it("refuses the approval hint anywhere but a creation", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    for (const args of [
      {
        method: "POST",
        path: `/ontology/operation-runs/${RUN_ID}/approve`,
        body: {},
        approval: "app",
      },
      {
        method: "POST",
        path: "/ontology/operation-runs",
        body: {},
        approval: "host-skip",
      },
    ]) {
      const response = await request(channel.port2, {
        type: "rpc",
        id: 32,
        method: "api",
        args,
      });
      expect(response).toMatchObject({
        error: 'api approval must be "app" and only on operation run creation.',
      });
    }
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("forwards app review decisions pinned to the project and attributed to the workspace", async () => {
    const workspaceId = "00000000-0000-4000-8000-000000000040";
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "approved" });
    const onOperationApprovalRequired = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        workspaceId,
        onEvent: vi.fn(),
        onOperationApprovalRequired,
      }),
    );

    let id = 40;
    for (const action of ["approve", "cancel", "request-revision"]) {
      const response = await request(channel.port2, {
        type: "rpc",
        id: id++,
        method: "api",
        args: {
          method: "POST",
          path: `/ontology/operation-runs/${RUN_ID}/${action}`,
          query: { project_id: "project-2" },
          body: {},
        },
      });
      expect(response).toMatchObject({ result: { id: RUN_ID } });
      expect(apiFetch).toHaveBeenLastCalledWith(
        `/ontology/operation-runs/${RUN_ID}/${action}?project_id=project-1`,
        expect.objectContaining({
          method: "POST",
          headers: { "X-Lodge-App-Workspace-Id": workspaceId },
        }),
      );
    }

    // Edits before a decision are marked as app code too: the server refuses
    // them on an agent's output held for human review.
    for (const edit of ["parameters", "target-properties"]) {
      await request(channel.port2, {
        type: "rpc",
        id: id++,
        method: "api",
        args: {
          method: "PATCH",
          path: `/ontology/operation-runs/${RUN_ID}/${edit}`,
          body: {},
        },
      });
      expect(apiFetch).toHaveBeenLastCalledWith(
        `/ontology/operation-runs/${RUN_ID}/${edit}?project_id=project-1`,
        expect.objectContaining({
          method: "PATCH",
          headers: { "X-Lodge-App-Workspace-Id": workspaceId },
        }),
      );
    }

    // Reads the decision UI needs, pinned the same way and not attributed.
    for (const path of [
      "/ontology/operation-runs",
      `/ontology/operation-runs/${RUN_ID}/events`,
    ]) {
      await request(channel.port2, {
        type: "rpc",
        id: id++,
        method: "api",
        args: { method: "GET", path, query: { status: "pending_approval" } },
      });
      const [url, init] = apiFetch.mock.calls.at(-1) ?? [];
      expect(String(url)).toContain("project_id=project-1");
      expect(init).not.toHaveProperty("headers");
    }

    // Execution is not a review decision, so it carries no attribution.
    await request(channel.port2, {
      type: "rpc",
      id: id++,
      method: "api",
      args: {
        method: "POST",
        path: `/ontology/operation-runs/${RUN_ID}/execute`,
        body: {},
      },
    });
    expect(apiFetch.mock.calls.at(-1)?.[1]).not.toHaveProperty("headers");
    expect(onOperationApprovalRequired).not.toHaveBeenCalled();
  });

  it("surfaces a server fault as a preview error as well", async () => {
    apiFetch.mockImplementation((path: string) =>
      path.startsWith("/ontology/operation-types?")
        ? Promise.resolve([{ id: TYPE_ID, name: "r", status: "active" }])
        : Promise.reject({ status: 503, message: "upstream unavailable" }),
    );
    const onEvent = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent,
      }),
    );

    await request(channel.port2, {
      type: "rpc",
      id: 9,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        query: {},
        body: { operation_type_id: TYPE_ID, target_entity_id: TARGET_ID },
      },
    });

    expect(onEvent).toHaveBeenCalledWith(
      expect.objectContaining({ type: "preview-event", level: "error" }),
    );
  });

  it("updates an existing pending run through the project-pinned SDK methods", async () => {
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "pending_approval" });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    const parametersResponse = await request(channel.port2, {
      type: "rpc",
      id: 2,
      method: "api",
      args: {
        method: "PATCH",
        path: `/ontology/operation-runs/${RUN_ID}/parameters`,
        query: {},
        body: { parameters: { message: "Revised" } },
      },
    });
    const targetResponse = await request(channel.port2, {
      type: "rpc",
      id: 3,
      method: "api",
      args: {
        method: "PATCH",
        path: `/ontology/operation-runs/${RUN_ID}/target-properties`,
        query: {},
        body: { properties: { draft: "Revised" } },
      },
    });

    expect(parametersResponse).toMatchObject({
      result: { id: RUN_ID, status: "pending_approval" },
    });
    expect(targetResponse).toMatchObject({
      result: { id: RUN_ID, status: "pending_approval" },
    });
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      `/ontology/operation-runs/${RUN_ID}/parameters?project_id=project-1`,
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ parameters: { message: "Revised" } }),
      }),
    );
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      `/ontology/operation-runs/${RUN_ID}/target-properties?project_id=project-1`,
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ properties: { draft: "Revised" } }),
      }),
    );
  });

  it("rejects project overrides, unlisted write routes, and oversized payloads", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "pending_approval" });

    // A caller-supplied project_id is dropped, not honored: the host sets
    // scope last so the workspace's own project always wins.
    await request(channel.port2, {
      type: "rpc",
      id: 4,
      method: "api",
      args: {
        method: "PATCH",
        path: `/ontology/operation-runs/${RUN_ID}/parameters`,
        query: { project_id: "project-2" },
        body: { parameters: {} },
      },
    });
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      `/ontology/operation-runs/${RUN_ID}/parameters?project_id=project-1`,
      expect.anything(),
    );

    apiFetch.mockClear();

    // A write verb on a route that is not in the table never happens, even
    // though the same path is readable.
    const unlisted = await request(channel.port2, {
      type: "rpc",
      id: 5,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/entities/unlisted",
        query: {},
        body: {},
      },
    });
    expect(unlisted).toMatchObject({
      error:
        "api route is not available to apps: POST /ontology/entities/unlisted",
    });

    const oversized = await request(channel.port2, {
      type: "rpc",
      id: 6,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        query: {},
        body: { value: "x".repeat(256 * 1024) },
      },
    });
    expect(oversized).toMatchObject({
      error: expect.stringContaining("App data request exceeds"),
    });
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("forwards the workspace project on every write, which is what scopes it", async () => {
    // The create and execute routes now enforce project_id server-side, the
    // same way the PATCH routes always did. The host's job is to put its own
    // project on the request and never let a caller's override through.
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "approved" });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    await request(channel.port2, {
      type: "rpc",
      id: 7,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        query: { project_id: "project-2" },
        body: { operation_type_id: TYPE_ID, target_entity_id: TARGET_ID },
      },
    });
    await request(channel.port2, {
      type: "rpc",
      id: 8,
      method: "api",
      args: {
        method: "POST",
        path: `/ontology/operation-runs/${RUN_ID}/execute`,
        query: {},
        body: {},
      },
    });

    for (const call of apiFetch.mock.calls) {
      expect(String(call[0])).toContain("project_id=project-1");
      expect(String(call[0])).not.toContain("project-2");
    }
  });

  it("refuses to let an app set the fields the server owns", async () => {
    apiFetch.mockResolvedValue({ id: RUN_ID, status: "approved" });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    for (const field of ["proposed_by_kind", "source_refs"]) {
      const response = await request(channel.port2, {
        type: "rpc",
        id: 20,
        method: "api",
        args: {
          method: "POST",
          path: "/ontology/operation-runs",
          query: {},
          body: {
            operation_type_id: TYPE_ID,
            target_entity_id: TARGET_ID,
            [field]: field === "source_refs" ? [{ forged: true }] : "system",
          },
        },
      });
      // Rejected rather than silently rewritten, so an app is told the field
      // is not its to set instead of watching it vanish from its own run.
      expect(response).toMatchObject({
        error: `api body may not set ${field}.`,
      });
    }
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
