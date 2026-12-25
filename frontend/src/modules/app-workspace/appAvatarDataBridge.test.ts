import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
  apiFetchCachedArrayBufferResult: vi.fn(),
}));

vi.mock("@/api/client", () => ({
  ...mocks,
  ApiRequestError: class ApiRequestError extends Error {
    status: number;

    constructor(error: { status: number; message: string }) {
      super(error.message);
      this.status = error.status;
    }
  },
}));

import { ApiRequestError } from "@/api/client";
import { attachAppDataBridge } from "./appDataBridge";

function request(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

describe("app avatar data bridge", () => {
  let dispose: (() => void) | null = null;

  afterEach(() => {
    dispose?.();
    dispose = null;
    vi.clearAllMocks();
  });

  it("transfers an authenticated entity avatar with its detected type", async () => {
    mocks.apiFetchArrayBuffer.mockResolvedValue(
      Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).buffer,
    );
    const channel = new MessageChannel();
    dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });

    const response = (await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "apiBinary",
      args: {
        path: "/assets/entity/cccccccc-0000-4000-8000-000000000001/avatar",
        query: {},
      },
    })) as { result: { buffer: ArrayBuffer; status: number } };

    expect(mocks.apiFetchArrayBuffer).toHaveBeenCalledWith(
      "/assets/entity/cccccccc-0000-4000-8000-000000000001/avatar?project_id=project-1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    // The host transfers the bytes; the shared assets module sniffs the type
    // from them, identically in the sandbox and over HTTP.
    expect(response.result.status).toBe(200);
    expect(Array.from(new Uint8Array(response.result.buffer))).toEqual([
      0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
    ]);
  });

  it("reports a missing avatar as a status rather than a failure", async () => {
    mocks.apiFetchArrayBuffer.mockRejectedValue(
      new ApiRequestError({ status: 404, message: "No avatar" }),
    );
    const channel = new MessageChannel();
    dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });

    const response = await request(channel.port2, {
      type: "rpc",
      id: 3,
      method: "apiBinary",
      args: {
        path: "/assets/entity/cccccccc-0000-4000-8000-000000000001/avatar",
        query: {},
      },
    });

    // 404 is an answer, not an error: the assets module turns it into null.
    expect(response).toMatchObject({ result: { status: 404 } });
  });

  it("refuses a path outside the binary route allowlist", async () => {
    const channel = new MessageChannel();
    dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });

    // Argument validation now lives in the shared module, which runs inside
    // the sandbox. The host's guarantee is narrower and independent: a path
    // that does not match a binary route never reaches the network, whatever
    // the app did to produce it.
    const response = await request(channel.port2, {
      type: "rpc",
      id: 2,
      method: "apiBinary",
      args: { path: "/assets/entity/not-an-id/avatar", query: {} },
    });

    expect(mocks.apiFetchArrayBuffer).not.toHaveBeenCalled();
    expect(response).toMatchObject({
      error:
        "apiBinary route is not available to apps: /assets/entity/not-an-id/avatar",
    });
  });

  it("does not let avatar traffic exhaust the ontology request budget", async () => {
    mocks.apiFetchArrayBuffer.mockResolvedValue(
      Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).buffer,
    );
    mocks.apiFetch.mockResolvedValue({ entity_types: [] });
    const channel = new MessageChannel();
    dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });

    for (let id = 1; id <= 120; id += 1) {
      const response = await request(channel.port2, {
        type: "rpc",
        id,
        method: "apiBinary",
        args: {
          path: "/assets/entity/cccccccc-0000-4000-8000-000000000001/avatar",
          query: {},
        },
      });
      expect(response).not.toMatchObject({
        error: "App data request limit reached.",
      });
    }

    const response = await request(channel.port2, {
      type: "rpc",
      id: 121,
      method: "api",
      args: {
        method: "GET",
        path: "/projects/current/ontology/effective",
        query: {},
      },
    });

    expect(response).toMatchObject({ result: { entity_types: [] } });
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      "/projects/project-1/ontology/effective?project_id=project-1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });
});
