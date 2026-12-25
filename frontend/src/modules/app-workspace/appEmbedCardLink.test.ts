/**
 * The summary-card action-link event channel, hop by hop: the embed frame's
 * card-link message reaches the host bridge's handler after validation, and
 * the app data bridge's registered sender posts a scoped embed-event onto
 * the app frame's port.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({
  apiFetch,
  apiFetchStream: vi.fn(),
  getApiEnvironmentContext: vi.fn(() => null),
}));

import { attachAppDataBridge } from "./appDataBridge";
import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";

function nextMessage(port: MessagePort): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.start();
  });
}

describe("summary-card link channel", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
  });

  it("delivers a valid card-link frame message to the handler", async () => {
    const onCardLink = vi.fn();
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"), {
      onCardLink,
    });
    disposers.push(connection.dispose);
    channel.port2.postMessage({
      type: "card-link",
      action: "open_school_page",
      entityId: "22222222-2222-4222-8222-222222222222",
    });
    await vi.waitFor(() =>
      expect(onCardLink).toHaveBeenCalledWith(
        "open_school_page",
        "22222222-2222-4222-8222-222222222222",
      ),
    );
  });

  it("drops malformed card-link messages instead of forwarding them", async () => {
    const onCardLink = vi.fn();
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"), {
      onCardLink,
    });
    disposers.push(connection.dispose);
    const entityId = "33333333-3333-4333-8333-333333333333";
    channel.port2.postMessage({ type: "card-link", action: "", entityId });
    channel.port2.postMessage({ type: "card-link", action: 7, entityId });
    channel.port2.postMessage({
      type: "card-link",
      action: "a".repeat(300),
      entityId,
    });
    // An entity id is a UUID; anything else never reaches the app.
    channel.port2.postMessage({ type: "card-link", action: "ok", entityId: "x" });
    // A valid trailing message proves the malformed ones were already
    // processed (ports are ordered) and dropped.
    channel.port2.postMessage({ type: "card-link", action: "ok", entityId });
    await vi.waitFor(() => expect(onCardLink).toHaveBeenCalledTimes(1));
    expect(onCardLink).toHaveBeenCalledWith("ok", entityId);
  });

  it("posts a scoped embed-event through the registered sender", async () => {
    const channel = new MessageChannel();
    const holder: {
      send:
        | ((embedId: string, name: string, payload: Record<string, unknown>) => void)
        | null;
    } = { send: null };
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        registerEmbedEventSender: (sender) => {
          holder.send = sender;
        },
      }),
    );
    expect(holder.send).not.toBeNull();
    const received = nextMessage(channel.port2);
    holder.send?.("network-1", "card-link", { action: "open", entityId: "e-1" });
    expect(await received).toEqual({
      type: "embed-event",
      embedId: "network-1",
      name: "card-link",
      payload: { action: "open", entityId: "e-1" },
    });
  });

  it("goes silent after the bridge is disposed", async () => {
    const channel = new MessageChannel();
    const holder: {
      send:
        | ((embedId: string, name: string, payload: Record<string, unknown>) => void)
        | null;
    } = { send: null };
    const dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
      registerEmbedEventSender: (sender) => {
        holder.send = sender;
      },
    });
    dispose();
    const messages: unknown[] = [];
    channel.port2.onmessage = (event) => messages.push(event.data);
    channel.port2.start();
    holder.send?.("network-1", "card-link", { action: "open", entityId: "e-1" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(messages).toEqual([]);
  });
});
