import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createContext, runInContext, runInNewContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";
import { APP_SDK_MODULE_SOURCE } from "./appSdkModule";
import { markReady as portableMarkReady } from "../../../../sdks/typescript/src/ready";

/**
 * The frame half of real-user timing, run from the real bootstrap script: the
 * request timer, the screen mark, and the guarantee that `markReady` does
 * nothing anywhere the host is absent.
 */

const HOST_HTML = readFileSync(
  fileURLToPath(new URL("../../../public/app-preview-host.html", import.meta.url)),
  "utf8",
);
const match = HOST_HTML.match(
  /<script id="lodge-app-preview-bootstrap">([\s\S]*?)<\/script>/,
);
if (!match) throw new Error("The preview host has no bootstrap.");
const HOST_SCRIPT = match[1];

interface FakePort {
  onmessage: ((event: MessageEvent) => void) | null;
  postMessage: ReturnType<typeof vi.fn>;
}

function bootFrame(clock: { now: number }) {
  const parent = { postMessage: vi.fn() };
  const listeners = new Map<string, (event: MessageEvent) => void>();
  const port: FakePort & { close: () => void; start: () => void } = {
    close: vi.fn(),
    onmessage: null,
    postMessage: vi.fn(),
    start: vi.fn(),
  };
  const previewWindow = {
    addEventListener: vi.fn((type: string, listener: (event: MessageEvent) => void) => {
      listeners.set(type, listener);
    }),
    clearInterval: vi.fn(),
    clearTimeout: vi.fn(),
    location: { hash: "#preview-nonce-1234567890" },
    parent,
    removeEventListener: vi.fn(),
    setInterval: vi.fn(() => 17),
    setTimeout: vi.fn(() => 23),
  };
  const context = createContext({
    window: previewWindow,
    TextDecoder,
    performance: { now: () => clock.now },
  }) as unknown as Record<string, unknown>;
  runInContext(HOST_SCRIPT, context as never);
  listeners.get("message")?.({
    data: { nonce: "preview-nonce-1234567890", type: "lodge-app-preview-connect" },
    ports: [port],
    source: parent,
  } as unknown as MessageEvent);
  return { context, port };
}

function lastMessage(port: FakePort, type: string): Record<string, unknown> | undefined {
  return port.postMessage.mock.calls
    .map((call) => call[0] as Record<string, unknown>)
    .filter((message) => message.type === type)
    .at(-1);
}

describe("frame request timing", () => {
  it("reports the end-to-end time of each answered request", async () => {
    const clock = { now: 1_000 };
    const { context, port } = bootFrame(clock);
    const pending = (context.__lodgeRpc as (m: string, a: unknown) => Promise<unknown>)(
      "api",
      { path: "/network/graph" },
    );
    const sent = port.postMessage.mock.calls[0][0] as { id: number };

    clock.now = 1_240;
    port.onmessage?.({ data: { type: "rpc-result", id: sent.id, result: { ok: true } } } as MessageEvent);
    await expect(pending).resolves.toEqual({ ok: true });

    expect(lastMessage(port, "rpc-timing")).toEqual({
      type: "rpc-timing",
      id: sent.id,
      wallMs: 240,
    });
  });

  it("reports the time of a failed request too", async () => {
    const clock = { now: 0 };
    const { context, port } = bootFrame(clock);
    const pending = (context.__lodgeRpc as (m: string, a: unknown) => Promise<unknown>)("api", {});
    const sent = port.postMessage.mock.calls[0][0] as { id: number };
    clock.now = 15;
    port.onmessage?.({ data: { type: "rpc-result", id: sent.id, error: "nope" } } as MessageEvent);
    await expect(pending).rejects.toThrow("nope");
    expect(lastMessage(port, "rpc-timing")?.wallMs).toBe(15);
  });

  it("does not time a request that waited on the person", async () => {
    const clock = { now: 0 };
    const { context, port } = bootFrame(clock);
    const pending = (context.__lodgeRpc as (m: string, a: unknown) => Promise<unknown>)("api", {});
    const sent = port.postMessage.mock.calls[0][0] as { id: number };
    port.onmessage?.({ data: { type: "rpc-waiting", id: sent.id } } as MessageEvent);
    clock.now = 90_000;
    port.onmessage?.({ data: { type: "rpc-result", id: sent.id, result: 1 } } as MessageEvent);
    await pending;
    expect(lastMessage(port, "rpc-timing")).toBeUndefined();
  });
});

describe("markReady", () => {
  it("sends nothing before the app has started", () => {
    const { context, port } = bootFrame({ now: 0 });
    (context.__lodgeMarkReady as (s: string) => void)("Roster");
    expect(lastMessage(port, "app-timing")).toBeUndefined();
  });

  it("does nothing, and cannot fail, where there is no host", () => {
    const original = (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady;
    delete (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady;
    try {
      expect(() => portableMarkReady("Roster")).not.toThrow();
    } finally {
      if (original) (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady = original;
    }
  });

  it("is a no-op in the workspace SDK module outside the host and calls the hook inside it", () => {
    const definition = APP_SDK_MODULE_SOURCE.match(
      /export const markReady = [\s\S]*?\n\};/,
    )?.[0];
    expect(definition).toBeDefined();
    const program = `${definition?.replace("export const", "var")}; markReady("Roster");`;

    expect(() => runInNewContext(program, {})).not.toThrow();

    const hook = vi.fn();
    runInNewContext(program, { __lodgeMarkReady: hook });
    expect(hook).toHaveBeenCalledWith("Roster");
  });

  it("calls the host hook when the host provides one", () => {
    const hook = vi.fn();
    (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady = hook;
    try {
      portableMarkReady("Roster");
      expect(hook).toHaveBeenCalledWith("Roster");
    } finally {
      delete (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady;
    }
  });

  it("is defined in the workspace SDK module and the portable SDK alike", () => {
    expect(APP_SDK_MODULE_SOURCE).toContain("export const markReady");
    expect(APP_SDK_MODULE_SOURCE).toContain("globalThis.__lodgeMarkReady");
  });
});
