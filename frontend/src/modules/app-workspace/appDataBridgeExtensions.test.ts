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

describe("app data bridge extensions", () => {
  const disposers: Array<() => void> = [];

  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
  });

  it("invokes a shared agent capability in captured project scope", async () => {
    apiFetch.mockResolvedValue({ total: 1, entities: [{ name: "Jordan" }] });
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
      id: 100,
      method: "call",
      args: {
        name: "query_ontology",
        arguments: { entity_type: "athlete" },
      },
    });

    expect(apiFetch).toHaveBeenCalledWith(
      "/app-workspaces/capabilities?project_id=project-1",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          action: "call",
          name: "query_ontology",
          arguments: { entity_type: "athlete" },
        }),
      }),
    );
    expect(response).toMatchObject({
      type: "rpc-result",
      id: 100,
      result: { total: 1 },
    });
  });

  it("mounts and controls a native network surface without API egress", async () => {
    const embeddedNetworkHost = {
      mount: vi.fn(),
      layout: vi.fn(),
      configure: vi.fn(),
      command: vi.fn().mockResolvedValue({ ok: true }),
      unmount: vi.fn(),
    };
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        embeddedNetworkHost,
      }),
    );
    const mounted = await request(channel.port2, {
      type: "rpc",
      id: 101,
      method: "networkEmbedMount",
      args: {
        id: "broadcast-map",
        rect: { x: 4, y: 8, width: 640, height: 360 },
        initialView: {
          graphs: [{ kind: "ontology", view: "geographic" }],
        },
      },
    });
    expect(mounted).toMatchObject({
      type: "rpc-result",
      id: 101,
      result: { id: "broadcast-map" },
    });
    expect(embeddedNetworkHost.mount).toHaveBeenCalledOnce();

    const controlled = await request(channel.port2, {
      type: "rpc",
      id: 102,
      method: "networkEmbedCommand",
      args: {
        id: "broadcast-map",
        command: { entity_types: ["team"], show_filters_panel: true },
      },
    });
    expect(controlled).toMatchObject({
      type: "rpc-result",
      id: 102,
      result: { ok: true },
    });
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
