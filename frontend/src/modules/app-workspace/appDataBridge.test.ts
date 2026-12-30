import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import { attachAppDataBridge } from "./appDataBridge";

function request(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

describe("app data bridge", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
  });

  it("returns the viewer-scoped effective entity types", async () => {
    apiFetch.mockResolvedValue({ entity_types: [{ name: "coach" }] });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const response = await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "api",
      args: {
        method: "GET",
        path: "/projects/current/ontology/effective",
        query: {},
      },
    });
    expect(apiFetch).toHaveBeenCalledWith(
      "/projects/project-1/ontology/effective?project_id=project-1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(response).toMatchObject({
      type: "rpc-result",
      id: 1,
      result: { entity_types: [{ name: "coach" }] },
    });
  });

  it("reads but never writes while the agent clicks through the app", async () => {
    apiFetch.mockResolvedValue({ items: [] });
    const channel = new MessageChannel();
    const mount = vi.fn();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        readOnly: true,
        embeddedNetworkHost: {
          mount, layout: vi.fn(), configure: vi.fn(), command: vi.fn(), unmount: vi.fn(),
        },
      }),
    );
    const read = await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "api",
      args: { method: "GET", path: "/projects/current/ontology/effective", query: {} },
    });
    expect(read).toMatchObject({ id: 1, result: { items: [] } });
    const mounted = await request(channel.port2, {
      type: "rpc",
      id: 4,
      method: "networkEmbedMount",
      args: {
        id: "map",
        rect: { x: 0, y: 0, width: 10, height: 10 },
        initialView: { graphs: [] },
      },
    });
    expect(mounted).toMatchObject({ id: 4, result: { id: "map" } });
    expect(mount).toHaveBeenCalledTimes(1);
    apiFetch.mockClear();

    // The report of what was seen does not open the door to a late save.
    channel.port2.postMessage({
      type: "preview-diagnostics", console: [], rendered: null, screenshot: null,
    });
    for (const [id, method, args] of [
      [2, "api", { method: "POST", path: "/ontology/operation-runs", body: {} }],
      [3, "someMethodAddedLater", {}],
    ] as const) {
      const refused = await request(channel.port2, { type: "rpc", id, method, args });
      expect(refused).toMatchObject({
        id,
        error: "Nothing was saved: the app is only being looked at.",
      });
    }
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("preserves the status, code and retry hint of a failed read for the app", async () => {
    apiFetch.mockRejectedValue({
      status: 503,
      message: "Summary projection is warming.",
      detail: "Summary projection is warming.",
      rawDetail: {
        code: "summary_projection_warming",
        message: "Summary projection is warming.",
        retry_after_seconds: 5,
      },
    });
    const onEvent = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({ port: channel.port1, projectId: "project-1", onEvent }),
    );

    const response = await request(channel.port2, {
      type: "rpc",
      id: 7,
      method: "api",
      args: {
        method: "GET",
        path: "/projects/current/ontology/effective",
        query: {},
      },
    });

    expect(response).toMatchObject({
      type: "rpc-result",
      id: 7,
      error: {
        message: "Summary projection is warming.",
        status: 503,
        code: "summary_projection_warming",
        details: { retry_after_seconds: 5 },
      },
    });
    // The SDK retries a 503 on its own, so it is not a preview error.
    expect(onEvent).not.toHaveBeenCalled();
  });

  it("keeps a client error's message generic but still reports its status", async () => {
    apiFetch.mockRejectedValue({
      status: 403,
      message: "Missing capability ontology.sensitive.read",
      rawDetail: "Missing capability ontology.sensitive.read",
    });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    const response = (await request(channel.port2, {
      type: "rpc",
      id: 8,
      method: "api",
      args: {
        method: "GET",
        path: "/projects/current/ontology/effective",
        query: {},
      },
    })) as { error: { message: string; status: number; code?: string } };

    expect(response.error.status).toBe(403);
    expect(response.error.code).toBeUndefined();
    expect(response.error.message).not.toContain("ontology.sensitive.read");
  });

  it("explains that a not-found read may be a private item, not a missing one", async () => {
    apiFetch.mockRejectedValue(
      Object.assign(new Error("Table not found"), {
        status: 404,
        detail: "Table not found",
      }),
    );
    const onEvent = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({ port: channel.port1, projectId: "project-1", onEvent }),
    );

    await request(channel.port2, {
      type: "rpc",
      id: 9,
      method: "api",
      args: { method: "GET", path: "/tables/cccccccc-0000-4000-8000-000000000013/preview", query: {} },
    });

    expect(onEvent).toHaveBeenCalledTimes(1);
    const message = String(onEvent.mock.calls[0][0].message);
    expect(message).toContain("App data request failed: Table not found.");
    expect(message).toContain("If it exists, it is not shared with you");
    expect(message).toContain("My files");
  });

  it("fixes project scope on allowlisted reads and passes the page through", async () => {
    apiFetch.mockResolvedValue({
      items: [{ id: "one" }, { id: "two" }],
      has_more: true,
      next_cursor: "c",
    });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const response = await request(channel.port2, {
      type: "rpc",
      id: 2,
      method: "api",
      args: {
        method: "GET",
        path: "/ontology/entities/page",
        query: {
          project_id: "project-2",
          limit: 2,
          offset: 40,
          fields: ["rating", "position"],
        },
      },
    });
    const url = String(apiFetch.mock.calls[0]?.[0]);
    expect(url.startsWith("/ontology/entities/page?")).toBe(true);
    expect(url).toContain("project_id=project-1");
    expect(url).not.toContain("project-2");
    expect(url).toContain("limit=2");
    expect(url).toContain("offset=40");
    expect(url).toContain("fields=rating&fields=position");
    expect(response).toMatchObject({
      result: {
        items: [{ id: "one" }, { id: "two" }],
        has_more: true,
        next_cursor: "c",
      },
    });
  });

  it("refuses reads outside the allowlist without calling the server", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const rejected = await request(channel.port2, {
      type: "rpc",
      id: 20,
      method: "api",
      args: { method: "GET", path: "/admin/users", query: {} },
    });
    expect(rejected).toMatchObject({
      error: "api route is not available to apps: GET /admin/users",
    });
    const write = await request(channel.port2, {
      type: "rpc",
      id: 21,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/relationships",
        query: {},
        body: {},
      },
    });
    expect(write).toMatchObject({
      error: "api route is not available to apps: POST /ontology/relationships",
    });
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("adds the captured project to getEntity and rejects project overrides", async () => {
    apiFetch.mockResolvedValue({ id: "00000000-0000-4000-8000-000000000001" });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const entityId = "00000000-0000-4000-8000-000000000001";
    await request(channel.port2, {
      type: "rpc",
      id: 3,
      method: "api",
      args: {
        method: "GET",
        path: `/ontology/entities/${entityId}`,
        query: {},
      },
    });
    expect(apiFetch.mock.calls[0]?.[0]).toBe(
      `/ontology/entities/${entityId}?project_id=project-1`,
    );

    const rejected = await request(channel.port2, {
      type: "rpc",
      id: 4,
      method: "api",
      args: {
        method: "GET",
        path: `/ontology/entities/${entityId}`,
        query: {},
        projectId: "project-2",
      },
    });
    expect(rejected).toMatchObject({
      error: "Unknown api option: projectId",
    });
  });

  it("lists governed operations in the captured project scope", async () => {
    apiFetch.mockResolvedValue([{ id: "operation-1", name: "set_rank" }]);
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const response = await request(channel.port2, {
      type: "rpc",
      id: 30,
      method: "api",
      args: {
        method: "GET",
        path: "/ontology/operation-types",
        query: { target_entity_type: "athlete_ranking" },
      },
    });
    expect(apiFetch.mock.calls[0]?.[0]).toContain("project_id=project-1");
    expect(apiFetch.mock.calls[0]?.[0]).toContain(
      "target_entity_type=athlete_ranking",
    );
    expect(response).toMatchObject({
      result: [{ id: "operation-1", name: "set_rank" }],
    });
  });

  // Resolving an operation type name, deciding whether an approved run
  // executes, and reading an entity's run history behind a scoped entity
  // read all moved into the shared SDK module, which runs both here and in
  // an external app. They are covered in appSdkOperations.test.ts against a
  // stub transport rather than re-driven through this port.

  it("rejects non-JSON action payloads without crashing the preview bridge", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const response = await request(channel.port2, {
      type: "rpc",
      id: 36,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/operation-runs",
        body: { parameters: { rank: 1n } },
      },
    });
    expect(response).toMatchObject({
      error: "App data request is not valid JSON.",
    });
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("stops a preview that exceeds the diagnostic event size limit", async () => {
    const onEvent = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent,
      }),
    );
    channel.port2.postMessage({
      type: "preview-event",
      level: "error",
      message: "x".repeat(64 * 1024 + 1),
    });
    await vi.waitFor(() => expect(onEvent).toHaveBeenCalled());
    expect(onEvent).toHaveBeenLastCalledWith(
      expect.objectContaining({
        message: expect.stringContaining("diagnostic event limit"),
      }),
    );
  });

  it("stops a preview after twenty distinct diagnostic events per minute", async () => {
    const onEvent = vi.fn();
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent,
      }),
    );
    for (let index = 0; index < 21; index += 1) {
      channel.port2.postMessage({
        type: "preview-event",
        level: "error",
        message: `failure-${index}`,
      });
    }
    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(21));
    expect(onEvent).toHaveBeenLastCalledWith(
      expect.objectContaining({
        message: expect.stringContaining("diagnostic event limit"),
      }),
    );
  });

  it("aborts in-flight viewer requests when the preview closes", async () => {
    let requestSignal: AbortSignal | undefined;
    apiFetch.mockImplementation(
      (_path: string, options: { signal: AbortSignal }) => {
        requestSignal = options.signal;
        return new Promise(() => undefined);
      },
    );
    const channel = new MessageChannel();
    const dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });
    channel.port2.postMessage({
      type: "rpc",
      id: 9,
      method: "api",
      args: { method: "GET", path: "/ontology/entities/page", query: {} },
    });
    await vi.waitFor(() => expect(requestSignal).toBeDefined());
    dispose();
    expect(requestSignal?.aborted).toBe(true);
    channel.port2.close();
  });

  it("scopes address search to the host project", async () => {
    apiFetch.mockResolvedValue([{ label: "Seattle, WA", latitude: 47.6, longitude: -122.3 }]);
    const channel = new MessageChannel();
    disposers.push(attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    }));
    await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "searchAddresses",
      args: { query: "Seattle, WA" },
    });
    expect(apiFetch).toHaveBeenCalledWith(
      "/app-workspaces/address-search?project_id=project-1",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ query: "Seattle, WA" }) }),
    );
    channel.port2.close();
  });

  it("sends an app fetch to the brokered endpoint under the host's project scope", async () => {
    apiFetch.mockResolvedValue({ status: 200, body: "{}", headers: {} });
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
      id: 1,
      method: "fetch",
      args: { url: "https://api.example.com/rows", method: "POST", body: "{}" },
    });

    // The app never names the project: scope comes from the host page, so an
    // app cannot ask for one it was not opened under.
    expect(apiFetch).toHaveBeenCalledWith(
      "/app-workspaces/fetch?project_id=project-1",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          url: "https://api.example.com/rows",
          method: "POST",
          headers: {},
          body: "{}",
        }),
      }),
    );
    channel.port2.close();
  });

  it("rejects an app fetch with no url before it reaches the server", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    const response = await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "fetch",
      args: { method: "GET" },
    });

    expect(response).toMatchObject({ error: "fetch requires a url." });
    expect(apiFetch).not.toHaveBeenCalled();
    channel.port2.close();
  });

  it("refuses an unknown fetch option rather than forwarding it", async () => {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    const response = await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "fetch",
      args: { url: "https://api.example.com/x", project_id: "project-2" },
    });

    expect(response).toMatchObject({
      error: "Unknown fetch option: project_id",
    });
    expect(apiFetch).not.toHaveBeenCalled();
    channel.port2.close();
  });
});
