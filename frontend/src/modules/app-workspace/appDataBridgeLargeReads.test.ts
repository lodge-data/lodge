import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch, apiFetchArrayBuffer } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));
vi.mock("@/api/client", () => ({ apiFetch, apiFetchArrayBuffer }));

import {
  MAX_INLINE_RESPONSE_BYTES as INLINE_LIMIT,
  MAX_RESPONSE_BYTES as RESPONSE_LIMIT,
  attachAppDataBridge,
} from "./appDataBridge";
import type { AppRpcResponse } from "./appPreviewProtocol";

function request(port: MessagePort, message: unknown): Promise<AppRpcResponse> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data as AppRpcResponse);
    port.postMessage(message);
    port.start();
  });
}

/** What the preview frame does with a response it is handed. */
function received(response: AppRpcResponse): unknown {
  if (response.resultBuffer instanceof ArrayBuffer) {
    return JSON.parse(new TextDecoder().decode(response.resultBuffer));
  }
  return response.result;
}

function rows(totalBytes: number): { entities: string[] } {
  const row = "x".repeat(1024);
  return { entities: Array.from({ length: totalBytes >> 10 }, () => row) };
}

describe("app data bridge large reads", () => {
  const disposers: Array<() => void> = [];

  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
    apiFetchArrayBuffer.mockReset();
  });

  function bridge(): MessagePort {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    return channel.port2;
  }

  it("sends a small read inline", async () => {
    apiFetch.mockResolvedValue({ entities: ["one"] });

    const response = await request(bridge(), {
      type: "rpc",
      id: 1,
      method: "call",
      args: { name: "query_ontology", arguments: {} },
    });

    expect(response.resultBuffer).toBeUndefined();
    expect(response.result).toEqual({ entities: ["one"] });
  });

  it("transfers compact summary bytes without parsing them in the host", async () => {
    const encoded = new TextEncoder().encode(
      JSON.stringify({ items: [{ entity_id: "one", summaries: [] }] }),
    ).buffer;
    apiFetchArrayBuffer.mockResolvedValue(encoded);

    const response = await request(bridge(), {
      type: "rpc",
      id: 11,
      method: "api",
      args: {
        method: "POST",
        path: "/ontology/entities/timeseries-snapshot/batch",
        query: {},
        body: { history_summary: { wire_format: "compact" } },
      },
    });

    expect(response.resultBuffer).toBeInstanceOf(ArrayBuffer);
    expect(encoded.byteLength).toBe(0);
    expect(received(response)).toEqual({
      items: [{ entity_id: "one", summaries: [] }],
    });
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("delivers a read past the inline limit as a transferred buffer", async () => {
    const payload = rows(INLINE_LIMIT + 512 * 1024);
    apiFetch.mockResolvedValue(payload);

    const response = await request(bridge(), {
      type: "rpc",
      id: 2,
      method: "call",
      args: { name: "query_ontology", arguments: {} },
    });

    expect(response.error).toBeUndefined();
    expect(response.resultBuffer).toBeInstanceOf(ArrayBuffer);
    expect(response.result).toBeUndefined();
    expect(received(response)).toEqual(payload);
  });

  it("re-encodes a cached large read instead of resending its buffer", async () => {
    const payload = rows(INLINE_LIMIT + 512 * 1024);
    apiFetch.mockResolvedValue(payload);
    const port = bridge();
    const args = { name: "query_ontology", arguments: {} };

    const first = await request(port, {
      type: "rpc",
      id: 3,
      method: "call",
      args,
    });
    const second = await request(port, {
      type: "rpc",
      id: 4,
      method: "call",
      args,
    });

    expect(apiFetch).toHaveBeenCalledTimes(1);
    expect(received(first)).toEqual(payload);
    expect(received(second)).toEqual(payload);
  });

  it("refuses a read past the response ceiling", async () => {
    apiFetch.mockResolvedValue(rows(RESPONSE_LIMIT + 1024 * 1024));

    const response = await request(bridge(), {
      type: "rpc",
      id: 5,
      method: "call",
      args: { name: "query_ontology", arguments: {} },
    });

    expect(response.result).toBeUndefined();
    expect(response.resultBuffer).toBeUndefined();
    expect(response.error).toBe(
      `App data response exceeds ${RESPONSE_LIMIT} bytes.`,
    );
  });
});
