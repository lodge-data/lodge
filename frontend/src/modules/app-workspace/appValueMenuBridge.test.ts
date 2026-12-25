import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

import { attachAppDataBridge } from "./appDataBridge";

const ENTITY = "a0000135-1111-4a5b-9c3d-000000000001";

function reply(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

const disposers: Array<() => void> = [];
afterEach(() => disposers.splice(0).forEach((dispose) => dispose()));

describe("value menu over the app data bridge", () => {
  function attach() {
    const channel = new MessageChannel();
    const onValueMenu = vi.fn();
    const onEvent = vi.fn();
    disposers.push(
      attachAppDataBridge({ port: channel.port1, projectId: "project-1", onEvent, onValueMenu }),
    );
    return { port: channel.port2, onValueMenu, onEvent };
  }

  it("opens the host menu for a valid request and answers null", async () => {
    const { port, onValueMenu } = attach();
    const response = await reply(port, {
      type: "rpc",
      id: 1,
      method: "valueMenu",
      args: { x: 4, y: 5, refs: [{ entityId: ENTITY, property: "school" }], derived: false },
    });
    expect(response).toEqual({ type: "rpc-result", id: 1, result: null });
    expect(onValueMenu).toHaveBeenCalledWith({
      x: 4,
      y: 5,
      refs: [{ entityId: ENTITY, property: "school" }],
      derived: false,
    });
  });

  it("refuses a malformed request without opening anything", async () => {
    const { port, onValueMenu } = attach();
    const response = (await reply(port, {
      type: "rpc",
      id: 2,
      method: "valueMenu",
      args: { x: 4, y: 5, refs: [{ entityId: "not-an-id" }] },
    })) as { error?: unknown };
    expect(response.error).toEqual(expect.any(String));
    expect(onValueMenu).not.toHaveBeenCalled();
  });

  it("opens once for repeated requests within one gesture", async () => {
    const { port, onValueMenu } = attach();
    const args = { x: 1, y: 1, refs: [{ entityId: ENTITY }], derived: false };
    await reply(port, { type: "rpc", id: 7, method: "valueMenu", args });
    await reply(port, { type: "rpc", id: 8, method: "valueMenu", args });
    expect(onValueMenu).toHaveBeenCalledTimes(1);
  });

  it("carries a derived value larger than an ordinary request allows", async () => {
    const { port, onValueMenu } = attach();
    // About 400 KB of references: past the 256 KB cap on data requests.
    const refs = Array.from({ length: 6_000 }, () => ({ entityId: ENTITY, property: "height_in" }));
    const response = await reply(port, {
      type: "rpc",
      id: 3,
      method: "valueMenu",
      args: { x: 0, y: 0, refs, derived: true },
    });
    expect(response).toEqual({ type: "rpc-result", id: 3, result: null });
    expect(onValueMenu.mock.calls[0]?.[0].refs).toHaveLength(6_000);
  });
});
