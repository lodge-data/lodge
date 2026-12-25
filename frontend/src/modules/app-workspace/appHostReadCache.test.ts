import { expect, it, vi } from "vitest";
import { attachAppDataBridge } from "./appDataBridge";
import type { AppRpcResponse } from "./appPreviewProtocol";

function request(port: MessagePort, id: number, path: string): Promise<AppRpcResponse> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data as AppRpcResponse);
    port.postMessage({ type: "rpc", id, method: "api", args: { method: "GET", path } });
    port.start();
  });
}

it("keeps ordinary frame read reuse but rechecks live operation reads on every request", async () => {
  const channel = new MessageChannel();
  let version = 1;
  const dispatch = vi.fn(async () => ({ version }));
  const detach = attachAppDataBridge({
    port: channel.port1, dispatch, onEvent: vi.fn(),
    cacheRead: (rpc) => (rpc.args as { path: string }).path !== "/ontology/operation-runs",
  });
  try {
    expect(await request(channel.port2, 1, "/ontology/entities/page")).toMatchObject({ result: { version: 1 } });
    version = 2;
    expect(await request(channel.port2, 2, "/ontology/entities/page")).toMatchObject({ result: { version: 1 } });
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(await request(channel.port2, 3, "/ontology/operation-runs")).toMatchObject({ result: { version: 2 } });
    version = 3;
    expect(await request(channel.port2, 4, "/ontology/operation-runs")).toMatchObject({ result: { version: 3 } });
    expect(dispatch).toHaveBeenCalledTimes(3);
  } finally { detach(); channel.port2.close(); }
});
