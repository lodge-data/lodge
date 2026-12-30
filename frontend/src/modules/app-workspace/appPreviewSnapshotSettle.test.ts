import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createContext, runInContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";

/**
 * The rendered snapshot the agent verifies against is taken once the app's
 * Lodge data requests have answered, not at a fixed moment after mount, so
 * an app that reads its records asynchronously is not reported in its
 * loading state. Runs the real bootstrap script with a manual clock.
 */

const HOST_HTML = readFileSync(
  fileURLToPath(new URL("../../../public/app-preview-host.html", import.meta.url)),
  "utf8",
);
const HOST_SCRIPT = HOST_HTML.match(
  /<script id="lodge-app-preview-bootstrap">([\s\S]*?)<\/script>/,
)?.[1];
if (!HOST_SCRIPT) throw new Error("The preview host has no bootstrap.");

interface Timer {
  id: number;
  at: number;
  fn: () => void;
}

const flushMicrotasks = async () => {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
};

function bootRunningApp(
  bodyText: () => string,
  extraGlobals: Record<string, unknown> = {},
  documentElement: object = { scrollWidth: 1024, scrollHeight: 768 },
) {
  const clock = { now: 0 };
  let timers: Timer[] = [];
  let nextTimerId = 1;
  const listeners = new Map<string, (event: MessageEvent) => void>();
  const port = {
    close: vi.fn(),
    onmessage: null as ((event: MessageEvent) => void) | null,
    postMessage: vi.fn(),
    start: vi.fn(),
  };
  const previewWindow = {
    addEventListener: (type: string, listener: (event: MessageEvent) => void) => {
      listeners.set(type, listener);
    },
    removeEventListener: vi.fn(),
    clearInterval: vi.fn(),
    setInterval: vi.fn(() => 0),
    setTimeout: (fn: () => void, ms: number) => {
      const id = nextTimerId++;
      timers.push({ id, at: clock.now + ms, fn });
      return id;
    },
    clearTimeout: (id: number) => {
      timers = timers.filter((timer) => timer.id !== id);
    },
    location: { hash: "#preview-nonce-1234567890" },
    parent: { postMessage: vi.fn() },
  };
  const document = {
    getElementById: () => null,
    querySelectorAll: () => [],
    images: [],
    styleSheets: [],
    head: { append: vi.fn() },
    get body() {
      return { innerText: bodyText(), children: [], querySelectorAll: () => [] };
    },
    documentElement,
    visibilityState: "visible",
  };
  const context = createContext({
    window: previewWindow,
    document,
    console: { log() {}, info() {}, warn() {}, error() {}, debug() {} },
    performance: { now: () => clock.now },
    requestAnimationFrame: (fn: () => void) => fn(),
    Blob: class {},
    URL: { createObjectURL: () => "blob:app", revokeObjectURL: () => {} },
    TextDecoder,
    ...extraGlobals,
  }) as unknown as Record<string, unknown>;
  runInContext(HOST_SCRIPT as string, context as never);
  listeners.get("message")?.({
    data: { nonce: "preview-nonce-1234567890", type: "lodge-app-preview-connect" },
    ports: [port],
    source: previewWindow.parent,
  } as unknown as MessageEvent);

  const advance = async (ms: number) => {
    const until = clock.now + ms;
    for (;;) {
      const due = timers
        .filter((timer) => timer.at <= until)
        .sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      timers = timers.filter((timer) => timer !== due);
      clock.now = due.at;
      due.fn();
      await flushMicrotasks();
    }
    clock.now = until;
    await flushMicrotasks();
  };

  const run = async () => {
    port.onmessage?.({
      data: { type: "run", javascript: "", css: "" },
    } as unknown as MessageEvent);
    await flushMicrotasks();
  };

  const request = () => {
    void (context.__lodgeRpc as (m: string, a: unknown) => Promise<unknown>)("api", {}).catch(
      () => {},
    );
    const sent = port.postMessage.mock.calls
      .map((call) => call[0] as { type: string; id: number })
      .filter((message) => message.type === "rpc")
      .at(-1);
    if (!sent) throw new Error("no request was sent");
    return sent.id;
  };

  const answer = (id: number) => {
    port.onmessage?.({
      data: { type: "rpc-result", id, result: { items: [] } },
    } as unknown as MessageEvent);
  };

  const diagnostics = () =>
    port.postMessage.mock.calls
      .map((call) => call[0] as { type: string; rendered?: Record<string, unknown> | null })
      .filter((message) => message.type === "preview-diagnostics");

  const markReady = (screen: string) =>
    (context.__lodgeMarkReady as (s: string) => void)(screen);

  return { advance, run, request, answer, diagnostics, markReady, port };
}

describe("preview snapshot timing", () => {
  it("waits for the app's data requests to answer before inspecting it", async () => {
    let text = "Reading linked records…";
    const app = bootRunningApp(() => text);
    await app.run();
    const id = app.request();

    await app.advance(5_000);
    expect(app.diagnostics()).toHaveLength(0);

    app.answer(id);
    text = "Safety stock NF-P100 1,900 385";
    await app.advance(300);
    expect(app.diagnostics()).toHaveLength(0);

    await app.advance(200);
    const [report] = app.diagnostics();
    expect(report.rendered?.body_text_sample).toBe("Safety stock NF-P100 1,900 385");
    expect(report.rendered?.data_requests_pending).toBe(0);
  });

  it("waits for a request the first answer led to", async () => {
    const app = bootRunningApp(() => "rows");
    await app.run();
    const first = app.request();
    await app.advance(300);
    app.answer(first);
    await app.advance(100);
    const second = app.request();
    await app.advance(1_000);
    expect(app.diagnostics()).toHaveLength(0);
    app.answer(second);
    await app.advance(500);
    expect(app.diagnostics()).toHaveLength(1);
  });

  it("reports at the cap with the requests still unanswered", async () => {
    const app = bootRunningApp(() => "Reading linked records…");
    await app.run();
    app.request();

    await app.advance(19_000);
    expect(app.diagnostics()).toHaveLength(0);

    await app.advance(1_500);
    const [report] = app.diagnostics();
    expect(report.rendered?.data_requests_pending).toBe(1);
  });

  it("does not wait on a request parked on the person", async () => {
    const app = bootRunningApp(() => "Approve this change?");
    await app.run();
    const id = app.request();
    app.port.onmessage?.({ data: { type: "rpc-waiting", id } } as unknown as MessageEvent);

    await app.advance(1_000);
    const [report] = app.diagnostics();
    expect(report.rendered?.data_requests_pending).toBe(0);
  });

  it("inspects as soon as the app marks its screen ready", async () => {
    const app = bootRunningApp(() => "Safety stock");
    await app.run();
    app.request();
    await app.advance(1_000);
    expect(app.diagnostics()).toHaveLength(0);

    app.markReady("SIOP Review");
    await app.advance(100);
    expect(app.diagnostics()).toHaveLength(1);
  });

  it("inspects an app that reads nothing shortly after mount", async () => {
    const app = bootRunningApp(() => "Static page");
    await app.run();
    await app.advance(800);
    expect(app.diagnostics()).toHaveLength(1);
  });
});

describe("preview screenshot context", () => {
  it("draws #root with the frame's body text styles and theme tokens", async () => {
    const sources: string[] = [];
    class FakeImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(value: string) {
        sources.push(value);
        queueMicrotask(() => this.onerror?.());
      }
    }
    const documentElement = { scrollWidth: 1024, scrollHeight: 768 };
    const rootValues: Record<string, string> = { "--background": "#191919" };
    const bodyValues: Record<string, string> = {
      "font-family": '"Geist", ui-sans-serif',
      color: "rgb(237, 237, 237)",
      "line-height": "a&b<c",
      "--background": "body-must-not-win",
    };
    const app = bootRunningApp(() => "Safety stock", {
      Image: FakeImage,
      getComputedStyle: (element: unknown) => {
        const values = element === documentElement ? rootValues : bodyValues;
        return { getPropertyValue: (name: string) => values[name] ?? "" };
      },
    }, documentElement);
    await app.run();
    await app.advance(800);

    expect(app.diagnostics()).toHaveLength(1);
    const svg = decodeURIComponent(sources[0].split(",").slice(1).join(","));
    const attribute = svg.match(/<div xmlns="http:\/\/www\.w3\.org\/1999\/xhtml" style="([^"]*)">/)?.[1];
    // A declaration ends at ";" before the next property name, not inside an entity.
    const declarations = (attribute ?? "").split(/;(?=[-a-z]+:|$)/).filter(Boolean);
    expect(declarations).toEqual([
      "--background:#191919",
      "font-family:&quot;Geist&quot;, ui-sans-serif",
      "line-height:a&amp;b&lt;c",
      "color:rgb(237, 237, 237)",
    ]);
  });
});
