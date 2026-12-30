// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AppEmbeddedNetworkHost } from "./appEmbeddedNetwork";
import type { AppNetworkFrameConnection } from "./appNetworkFrameBridge";
import {
  APP_NETWORK_FRAME_CONNECT,
  APP_NETWORK_FRAME_READY,
} from "./appNetworkEmbedProtocol";
import type { AppThemeSnapshot } from "./appTheme";
import { useAppEmbeddedNetworks } from "./useAppEmbeddedNetworks";

const EMBED_ID = "map-1";
const RECT = { x: 0, y: 0, width: 640, height: 480 };

let root: Root | null;
let host: AppEmbeddedNetworkHost;
let rendererFrame: HTMLIFrameElement;
let frameWindow: Window;
let connection: {
  [K in keyof AppNetworkFrameConnection]: ReturnType<typeof vi.fn>;
};
let attach: ReturnType<typeof vi.fn>;

function Harness({ sessionKey }: { sessionKey: string }) {
  // The renderer frame is a child of the app document's window, which is
  // how the host tells it apart from the untrusted app document itself.
  const iframeRef = {
    current: {
      contentWindow: { length: 1, 0: frameWindow },
    } as unknown as HTMLIFrameElement,
  };
  const networks = useAppEmbeddedNetworks({
    iframeRef,
    projectId: "project-1",
    sessionKey,
    theme: () => ({}) as AppThemeSnapshot,
    attach: attach as unknown as (
      port: MessagePort,
      embedId: string,
    ) => AppNetworkFrameConnection,
  });
  useEffect(() => {
    host = networks.host;
  }, [networks.host]);
  return null;
}

async function render(sessionKey = "light:default") {
  await act(async () => root?.render(<Harness sessionKey={sessionKey} />));
}

async function unmountHost() {
  await act(async () => root?.unmount());
  root = null;
}

function announceFrame(id = EMBED_ID) {
  window.dispatchEvent(
    new MessageEvent("message", {
      data: { type: APP_NETWORK_FRAME_READY, id },
      source: frameWindow,
    }),
  );
}

async function elapse(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(async () => {
  vi.useFakeTimers();
  rendererFrame = document.createElement("iframe");
  document.body.append(rendererFrame);
  frameWindow = rendererFrame.contentWindow!;
  vi.spyOn(frameWindow, "postMessage").mockImplementation(() => undefined);
  connection = {
    command: vi.fn(async (command: Record<string, unknown>) => ({
      ran: command.action,
    })),
    picture: vi.fn(),
    configure: vi.fn(),
    theme: vi.fn(),
    dispose: vi.fn(),
  };
  attach = vi.fn(() => connection);
  root = createRoot(document.createElement("div"));
  await render();
});

afterEach(async () => {
  await unmountHost();
  rendererFrame.remove();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("delivers commands queued before a frame that connects after 5s, in order", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  const first = host.command(EMBED_ID, { action: "first" });
  const second = host.command(EMBED_ID, { action: "second" });
  await elapse(30_000);
  expect(connection.command).not.toHaveBeenCalled();

  announceFrame();

  await expect(Promise.all([first, second])).resolves.toEqual([
    { ran: "first" },
    { ran: "second" },
  ]);
  expect(connection.command.mock.calls.map(([command]) => command)).toEqual([
    { action: "first" },
    { action: "second" },
  ]);
  expect(attach).toHaveBeenCalledTimes(1);
  expect(frameWindow.postMessage).toHaveBeenCalledWith(
    expect.objectContaining({ type: APP_NETWORK_FRAME_CONNECT, id: EMBED_ID }),
    expect.objectContaining({ targetOrigin: "*" }),
  );
});

it("keeps a command waiting across a theme change until the frame connects", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  const outcome = host.command(EMBED_ID, { action: "fit" });

  await render("dark:default");
  await elapse(10_000);
  announceFrame();

  await expect(outcome).resolves.toEqual({ ran: "fit" });
});

it("sends a command straight to a frame that is already connected", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  announceFrame();

  await expect(host.command(EMBED_ID, { action: "fit" })).resolves.toEqual({
    ran: "fit",
  });
});

it("rejects a waiting command when its pane unmounts", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  const outcome = host.command(EMBED_ID, { action: "fit" });

  host.unmount(EMBED_ID);

  await expect(outcome).rejects.toThrow("Embedded network is not mounted.");
  announceFrame();
  expect(attach).not.toHaveBeenCalled();
});

it("rejects a waiting command when the host goes away", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  const rejection = expect(
    host.command(EMBED_ID, { action: "fit" }),
  ).rejects.toThrow("Embedded network frame closed.");

  await unmountHost();

  await rejection;
});

it("gives up on a frame that never arrives only after the long ceiling", async () => {
  host.mount({ id: EMBED_ID, rect: RECT, initialData: {} });
  const rejection = expect(
    host.command(EMBED_ID, { action: "fit" }),
  ).rejects.toThrow("Embedded network did not become ready.");

  await elapse(119_000);
  expect(connection.command).not.toHaveBeenCalled();
  await elapse(1_000);

  await rejection;
});
