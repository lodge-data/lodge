import { afterEach, describe, expect, it, vi } from "vitest";

const { attachAppDataBridge, disposeBridge } = vi.hoisted(() => ({
  attachAppDataBridge: vi.fn(),
  disposeBridge: vi.fn(),
}));
vi.mock("./appDataBridge", () => ({ attachAppDataBridge }));

import { attachAppPreviewSession } from "./appPreviewSession";
import { APP_EXTERNAL_LINK } from "./appExternalLinks";

type MessageListener = (event: MessageEvent<unknown>) => void;

function installWindow() {
  let listener: MessageListener | null = null;
  const removeEventListener = vi.fn((type: string, next: MessageListener) => {
    if (type === "message" && listener === next) listener = null;
  });
  const fakeWindow = {
    addEventListener: vi.fn((type: string, next: MessageListener) => {
      if (type === "message") listener = next;
    }),
    removeEventListener,
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    open: vi.fn(),
    location: { origin: "https://lodge.test" },
  };
  vi.stubGlobal("window", fakeWindow);
  return {
    dispatch(event: { source?: unknown; data?: unknown }) {
      listener?.(event as MessageEvent<unknown>);
    },
    listener: () => listener,
    removeEventListener,
  };
}

describe("app preview session", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("ignores the wrong source and nonce, then transfers one port exactly once", async () => {
    attachAppDataBridge.mockReturnValue(disposeBridge);
    const events = installWindow();
    const contentWindow = { postMessage: vi.fn() };
    const iframe = { contentWindow } as unknown as HTMLIFrameElement;
    const embeddedNetworkHost = {
      mount: vi.fn(),
      layout: vi.fn(),
      configure: vi.fn(),
      command: vi.fn(),
      unmount: vi.fn(),
    };
    const onOperationApprovalRequired = vi.fn();
    const dispose = attachAppPreviewSession({
      iframe,
      nonce: "nonce-12345678901234567890",
      projectId: "project-1",
      result: { javascript: "export {};", css: "" },
      theme: () => ({
        mode: "dark",
        tone: "neutral",
        tokens: { "--background": "black" },
      }),
      onEvent: vi.fn(),
      embeddedNetworkHost,
      onOperationApprovalRequired,
    });

    events.dispatch({
      source: {},
      data: {
        type: "lodge-app-preview-ready",
        nonce: "nonce-12345678901234567890",
      },
    });
    events.dispatch({
      source: contentWindow,
      data: { type: "lodge-app-preview-ready", nonce: "wrong" },
    });
    expect(contentWindow.postMessage).toHaveBeenCalledOnce();
    expect(contentWindow.postMessage).toHaveBeenLastCalledWith(
      {
        type: "lodge-app-preview-probe",
        nonce: "nonce-12345678901234567890",
      },
      "*",
    );

    const ready = {
      source: contentWindow,
      data: {
        type: "lodge-app-preview-ready",
        nonce: "nonce-12345678901234567890",
      },
    };
    events.dispatch(ready);
    events.dispatch(ready);

    expect(attachAppDataBridge).toHaveBeenCalledTimes(1);
    expect(attachAppDataBridge).toHaveBeenCalledWith(
      expect.objectContaining({
        embeddedNetworkHost,
        onOperationApprovalRequired,
      }),
    );
    expect(contentWindow.postMessage).toHaveBeenCalledTimes(2);
    const [, , transferred] = contentWindow.postMessage.mock.calls[1] ?? [];
    expect(transferred).toHaveLength(1);
    expect(transferred[0]).toBeInstanceOf(MessagePort);
    await expect(channelRun(transferred[0])).resolves.toMatchObject({
      type: "run",
      theme: {
        mode: "dark",
        tone: "neutral",
        tokens: { "--background": "black" },
      },
    });
    expect(events.listener()).not.toBeNull();
    vi.stubGlobal("navigator", { userActivation: { isActive: true } });
    const link = {
      type: APP_EXTERNAL_LINK,
      nonce: ready.data.nonce,
      href: "https://example.com/report",
    };
    events.dispatch({ source: {}, data: link });
    events.dispatch({
      source: contentWindow,
      data: { ...link, nonce: "wrong" },
    });
    expect(window.open).not.toHaveBeenCalled();
    events.dispatch({ source: contentWindow, data: link });
    expect(window.open).toHaveBeenCalledExactlyOnceWith(
      link.href,
      "_blank",
      "noopener,noreferrer",
    );
    dispose();
    expect(events.listener()).toBeNull();
  });

  it("removes the listener and disposes the bridge during cleanup", () => {
    attachAppDataBridge.mockReturnValue(disposeBridge);
    const events = installWindow();
    const contentWindow = { postMessage: vi.fn() };
    const dispose = attachAppPreviewSession({
      iframe: { contentWindow } as unknown as HTMLIFrameElement,
      nonce: "nonce-12345678901234567890",
      projectId: "project-1",
      result: { javascript: "", css: "" },
      theme: () => ({ mode: "light", tone: "warm", tokens: {} }),
      onEvent: vi.fn(),
    });
    events.dispatch({
      source: contentWindow,
      data: {
        type: "lodge-app-preview-ready",
        nonce: "nonce-12345678901234567890",
      },
    });

    dispose();
    expect(disposeBridge).toHaveBeenCalledTimes(1);
    expect(events.removeEventListener).toHaveBeenCalledWith(
      "message",
      expect.any(Function),
    );
  });

  it("re-themes the running app over its port, and stops once detached", async () => {
    attachAppDataBridge.mockReturnValue(disposeBridge);
    const events = installWindow();
    const contentWindow = { postMessage: vi.fn() };
    const registerThemeSender = vi.fn();
    const dispose = attachAppPreviewSession({
      iframe: { contentWindow } as unknown as HTMLIFrameElement,
      nonce: "nonce-12345678901234567890",
      projectId: "project-1",
      result: { javascript: "export {};", css: "" },
      theme: () => ({ mode: "light", tone: "neutral", tokens: {} }),
      onEvent: vi.fn(),
      registerThemeSender,
    });
    expect(registerThemeSender).not.toHaveBeenCalled();
    events.dispatch({
      source: contentWindow,
      data: {
        type: "lodge-app-preview-ready",
        nonce: "nonce-12345678901234567890",
      },
    });
    expect(registerThemeSender).toHaveBeenCalledOnce();
    const port = contentWindow.postMessage.mock.calls[1]?.[2]?.[0] as MessagePort;
    const received = channelMessages(port);
    const send = registerThemeSender.mock.calls[0][0] as (theme: unknown) => void;
    const dark = { mode: "dark", tone: "neutral", tokens: { "--background": "black" } };
    send(dark);
    await expect(received.next(2)).resolves.toEqual([
      expect.objectContaining({ type: "run" }),
      { type: "theme", theme: dark },
    ]);
    dispose();
    send({ mode: "light", tone: "neutral", tokens: {} });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(received.all()).toHaveLength(2);
  });
});

function channelMessages(port: MessagePort) {
  const messages: unknown[] = [];
  let waiter: { count: number; resolve: (value: unknown[]) => void } | null = null;
  port.onmessage = (event) => {
    messages.push(event.data);
    if (waiter && messages.length >= waiter.count) waiter.resolve(messages.slice());
  };
  port.start();
  return {
    all: () => messages.slice(),
    next: (count: number) =>
      new Promise<unknown[]>((resolve) => {
        if (messages.length >= count) resolve(messages.slice());
        else waiter = { count, resolve };
      }),
  };
}

function channelRun(port: MessagePort): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.start();
  });
}
