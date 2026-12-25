import { describe, expect, it, vi } from "vitest";
import {
  APP_NETWORK_EMBED_RPC_UNHANDLED,
  dispatchAppNetworkEmbedRpc,
  type AppEmbeddedNetworkHost,
} from "./appEmbeddedNetwork";

function host(): AppEmbeddedNetworkHost {
  return {
    mount: vi.fn(),
    layout: vi.fn(),
    configure: vi.fn(),
    command: vi.fn().mockResolvedValue({ ok: true }),
    unmount: vi.fn(),
  };
}

describe("embedded network app RPC", () => {
  it("mounts a bounded native view and forwards control commands", async () => {
    const target = host();
    await dispatchAppNetworkEmbedRpc(
      "networkEmbedMount",
      {
        id: "primary-network",
        rect: { x: 12, y: 24, width: 800, height: 480 },
        initialView: {
          graphs: [{ kind: "ontology", view: "geographic" }],
        },
      },
      target,
    );
    expect(target.mount).toHaveBeenCalledWith({
      id: "primary-network",
      rect: { x: 12, y: 24, width: 800, height: 480 },
      initialData: {
        graphs: [{ kind: "ontology", view: "geographic" }],
      },
    });

    await expect(
      dispatchAppNetworkEmbedRpc(
        "networkEmbedCommand",
        {
          id: "primary-network",
          command: { show_filters_panel: true },
        },
        target,
      ),
    ).resolves.toEqual({ ok: true });
    expect(target.command).toHaveBeenCalledWith("primary-network", {
      show_filters_panel: true,
    });
  });

  it("rejects invalid geometry and leaves unrelated RPC methods alone", async () => {
    const target = host();
    await expect(
      dispatchAppNetworkEmbedRpc(
        "networkEmbedMount",
        {
          id: "primary-network",
          rect: { x: 0, y: 0, width: 0, height: 480 },
        },
        target,
      ),
    ).rejects.toThrow("width and height must be positive");
    await expect(
      dispatchAppNetworkEmbedRpc("listEntities", {}, target),
    ).resolves.toBe(APP_NETWORK_EMBED_RPC_UNHANDLED);
  });

  it("rejects oversized native surfaces", async () => {
    await expect(
      dispatchAppNetworkEmbedRpc(
        "networkEmbedMount",
        {
          id: "primary-network",
          rect: { x: 0, y: 0, width: 8_193, height: 480 },
          initialView: {},
        },
        host(),
      ),
    ).rejects.toThrow("may not exceed 8192px");
  });

  it("rejects oversized initial view payloads", async () => {
    await expect(
      dispatchAppNetworkEmbedRpc(
        "networkEmbedMount",
        {
          id: "primary-network",
          rect: { x: 0, y: 0, width: 800, height: 480 },
          initialView: { label: "x".repeat(256 * 1024) },
        },
        host(),
      ),
    ).rejects.toThrow("may not exceed 262144 bytes");
  });
});
