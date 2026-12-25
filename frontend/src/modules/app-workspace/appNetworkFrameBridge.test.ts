import { afterEach, describe, expect, it, vi } from "vitest";
import { apiFetchStream } from "@/api/client";
import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";
import type { AppNetworkFrameResponse } from "./appNetworkEmbedProtocol";

vi.mock("@/api/client", () => ({
  apiFetchStream: vi.fn(),
  getApiEnvironmentContext: vi.fn(() => null),
}));

const fetchMock = vi.mocked(apiFetchStream);
const connections: Array<{ dispose: () => void }> = [];

afterEach(() => {
  for (const connection of connections.splice(0)) connection.dispose();
  fetchMock.mockReset();
  vi.useRealTimers();
});

function responseFrom(port: MessagePort): Promise<AppNetworkFrameResponse> {
  return new Promise((resolve) => {
    port.addEventListener(
      "message",
      (event: MessageEvent<AppNetworkFrameResponse>) => resolve(event.data),
      { once: true },
    );
    port.start();
  });
}

function responsesFrom(
  port: MessagePort,
  count: number,
): Promise<AppNetworkFrameResponse[]> {
  return new Promise((resolve) => {
    const messages: AppNetworkFrameResponse[] = [];
    port.addEventListener(
      "message",
      (event: MessageEvent<AppNetworkFrameResponse>) => {
        messages.push(event.data);
        if (messages.length === count) resolve(messages);
      },
    );
    port.start();
  });
}

describe("embedded network frame bridge", () => {
  it("allows a slow startup command to finish after the old five-second deadline", async () => {
    vi.useFakeTimers();
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const command = connection.command({ view_mode: "geographic" });
    const request = responseFrom(channel.port2);

    await expect(request).resolves.toMatchObject({
      type: "command",
      requestId: 1,
    });
    await vi.advanceTimersByTimeAsync(5_001);
    channel.port2.postMessage({
      type: "request-result",
      requestId: 1,
      result: { ok: true },
    });

    await expect(command).resolves.toEqual({ ok: true });
  });

  it("pushes configuration and theme changes to the frame until disposed", async () => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    const theme = { mode: "dark" as const, tone: "neutral" as const, tokens: {} };
    const received = responsesFrom(channel.port2, 2);
    connection.configure({ graphs: [] });
    connection.theme(theme);
    await expect(received).resolves.toEqual([
      { type: "configure", initialData: { graphs: [] } },
      { type: "theme", theme },
    ]);
    const after = vi.fn();
    channel.port2.addEventListener("message", after);
    connection.dispose();
    connection.theme({ ...theme, mode: "light" });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(after).not.toHaveBeenCalled();
  });

  it("proxies bounded native network reads", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ nodes: 3 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 4,
      path: "/network/graph?project_id=project-1",
      init: { method: "GET", headers: [], body: null },
    });

    await expect(result).resolves.toMatchObject({
      type: "fetch-result",
      requestId: 4,
      status: 200,
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/network/graph?project_id=project-1",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("loads the public locale catalog required by the embedded renderer", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify([{ code: "en", rtl: false }]), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 5,
      path: "/i18n/locales",
      init: { method: "GET", headers: [], body: null },
    });

    await expect(result).resolves.toMatchObject({
      type: "fetch-result",
      requestId: 5,
      status: 200,
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/i18n/locales",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("streams operational map events without buffering the connection", async () => {
    const encoded = new TextEncoder().encode("event: ready\ndata: {}\n\n");
    fetchMock.mockResolvedValue(
      new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(encoded);
            controller.close();
          },
        }),
        { headers: { "content-type": "text/event-stream" } },
      ),
    );
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const messages = responsesFrom(channel.port2, 3);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 6,
      path: "/realtime/projects/project-1/operational-map/events",
      init: { method: "GET", headers: [], body: null },
    });

    await expect(messages).resolves.toMatchObject([
      { type: "fetch-stream-start", requestId: 6, status: 200 },
      { type: "fetch-stream-chunk", requestId: 6, done: false },
      { type: "fetch-stream-chunk", requestId: 6, done: true },
    ]);
  });

  it("rejects paths outside the native renderer surface", async () => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 8,
      path: "/admin/api-keys",
      init: { method: "GET", headers: [], body: null },
    });

    await expect(result).resolves.toMatchObject({
      type: "request-result",
      requestId: 8,
      error: "The embedded network requested an unsupported API path.",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["GET", "POST"].flatMap((method) => [
    [method, "/connectors/connection-1/credentials"],
    [method, "/connectors/accounts/connection-1/credentials?project_id=project-1"],
  ]))("refuses credential management over the actual frame port: %s %s", async (method, path) => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);
    channel.port2.postMessage({ type: "fetch", requestId: 81, path,
      init: { method, headers: [], body: method === "POST" ? "{}" : null } });
    await expect(result).resolves.toMatchObject({ type: "request-result", requestId: 81,
      error: "The embedded network requested an unsupported API path." });
    expect(fetchMock).not.toHaveBeenCalled();
    channel.port2.close();
  });

  it.each([
    "/network/../admin/api-keys",
    "/network/%2e%2e%2fadmin/api-keys",
    "/network/graph?project_id=project-2",
    // A project the app does not read: no workspace, so no declared sources.
    // Reads of a declared source are covered in appPreviewSources.test.ts.
  ])("rejects normalized or undeclared cross-project path %s", async (path) => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 9,
      path,
      init: { method: "GET", headers: [], body: null },
    });

    await expect(result).resolves.toMatchObject({
      type: "request-result",
      requestId: 9,
      error: "The embedded network requested an unsupported API path.",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects a JSON body naming a project the app does not read", async () => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"));
    connections.push(connection);
    const result = responseFrom(channel.port2);

    channel.port2.postMessage({
      type: "fetch",
      requestId: 10,
      path: "/network/geo/object-states",
      init: {
        method: "POST",
        headers: [["content-type", "application/json"]],
        body: JSON.stringify({ project_id: "project-2" }),
      },
    });

    await expect(result).resolves.toMatchObject({
      type: "request-result",
      requestId: 10,
      error: "The embedded network request crossed project scope.",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("relays a well-formed open-entity event to the host and drops the rest", async () => {
    const channel = new MessageChannel();
    const opened: string[] = [];
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"), {
      onOpenEntity: (entityId) => opened.push(entityId),
    });
    connections.push(connection);
    channel.port2.postMessage({
      type: "open-entity",
      entityId: "11111111-1111-4111-8111-111111111111",
    });
    // A frame cannot steer the host to an arbitrary path through this event.
    channel.port2.postMessage({ type: "open-entity", entityId: "../admin" });
    channel.port2.postMessage({ type: "open-entity", entityId: 42 });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(opened).toEqual(["11111111-1111-4111-8111-111111111111"]);
  });
});
