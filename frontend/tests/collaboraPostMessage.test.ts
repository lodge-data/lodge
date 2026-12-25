/**
 * Unit tests for the Collabora postMessage bridge.
 *
 * The bridge needs a window to register its ``message`` listener on,
 * but Lodge's vitest runs in pure Node — no jsdom / happy-dom. We
 * inject a tiny mock host window that captures the registered handler
 * so each test can drive the bridge by calling that handler with a
 * synthetic ``MessageEvent``-shaped object.
 *
 * What we care about:
 *  - Origin gating: messages from foreign origins must NOT fire
 *    handlers. This is the bridge's security-critical property — without
 *    it, any page that knows the workspace URL could ``postMessage``
 *    saves / closes into Lodge.
 *  - Dispatch coverage: every known incoming MessageId routes to the
 *    matching handler.
 *  - Send target: ``send`` must use the expected origin, never "*".
 *    Reset_Access_Token carries the WOPI JWT in plaintext.
 *  - Dispose cleanly: no events fire and ``send`` is a no-op after.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  attachCollaboraBridge,
  type CollaboraBridgeHandlers,
} from "@/modules/document-workspaces/collaboraPostMessage";

const COLLAB_ORIGIN = "https://collabora.example.com";

interface MockHostWindow {
  addEventListener: ReturnType<typeof vi.fn>;
  removeEventListener: ReturnType<typeof vi.fn>;
  /** Captured handler — the test calls this to simulate a postMessage. */
  fire: (origin: string, data: unknown, source?: Window) => void;
}

function makeHostWindow(iframeWindow: Window): MockHostWindow {
  let registered:
    | ((event: { origin: string; source?: Window; data: unknown }) => void)
    | null = null;
  const addEventListener = vi.fn(
    (_event: string, handler: (e: { origin: string; data: unknown }) => void) =>
      (registered = handler),
  );
  const removeEventListener = vi.fn(() => {
    registered = null;
  });
  return {
    addEventListener,
    removeEventListener,
    fire: (origin, data, source = iframeWindow) => {
      if (!registered) return;
      registered({
        origin,
        source,
        data: typeof data === "string" ? data : JSON.stringify(data),
      });
    },
  };
}

describe("attachCollaboraBridge", () => {
  let handlers: Required<
    Pick<
      CollaboraBridgeHandlers,
      "onLoaded" | "onSave" | "onModifiedChange" | "onClose" | "onError"
    >
  >;
  let bridge: ReturnType<typeof attachCollaboraBridge>;
  let postMessageSpy: ReturnType<typeof vi.fn>;
  let host: MockHostWindow;

  beforeEach(() => {
    handlers = {
      onLoaded: vi.fn(),
      onSave: vi.fn(),
      onModifiedChange: vi.fn(),
      onClose: vi.fn(),
      onError: vi.fn(),
    };
    postMessageSpy = vi.fn();
    const iframeWindow = { postMessage: postMessageSpy } as unknown as Window;
    host = makeHostWindow(iframeWindow);
    bridge = attachCollaboraBridge({
      iframeWindow,
      expectedOrigin: COLLAB_ORIGIN,
      handlers,
      hostWindow: host,
    });
  });

  afterEach(() => {
    bridge.dispose();
  });

  it("fires onLoaded only on Document_Loaded", () => {
    host.fire(COLLAB_ORIGIN, {
      MessageId: "App_LoadingStatus",
      Values: { Status: "Document_Loading" },
    });
    expect(handlers.onLoaded).not.toHaveBeenCalled();

    host.fire(COLLAB_ORIGIN, {
      MessageId: "App_LoadingStatus",
      Values: { Status: "Document_Loaded" },
    });
    expect(handlers.onLoaded).toHaveBeenCalledTimes(1);
  });

  it("fires onSave with the success flag from Action_Save_Resp", () => {
    host.fire(COLLAB_ORIGIN, {
      MessageId: "Action_Save_Resp",
      Values: { success: true },
    });
    host.fire(COLLAB_ORIGIN, {
      MessageId: "Action_Save_Resp",
      Values: { success: false },
    });
    expect(handlers.onSave).toHaveBeenCalledTimes(2);
    expect(handlers.onSave).toHaveBeenNthCalledWith(1, true);
    expect(handlers.onSave).toHaveBeenNthCalledWith(2, false);
  });

  it("forwards Doc_ModifiedStatus to onModifiedChange", () => {
    host.fire(COLLAB_ORIGIN, {
      MessageId: "Doc_ModifiedStatus",
      Values: { Modified: true },
    });
    expect(handlers.onModifiedChange).toHaveBeenCalledWith(true);
  });

  it("forwards Action_Close to onClose", () => {
    host.fire(COLLAB_ORIGIN, { MessageId: "Action_Close" });
    expect(handlers.onClose).toHaveBeenCalled();
  });

  it("forwards Action_LoadingError to onError with the Collabora message", () => {
    host.fire(COLLAB_ORIGIN, {
      MessageId: "Action_LoadingError",
      Values: { errorMsg: "file not found" },
    });
    expect(handlers.onError).toHaveBeenCalledWith("file not found");
  });

  it("ignores messages from a foreign origin", () => {
    host.fire("https://collabora-evil.example.com", {
      MessageId: "Action_Save_Resp",
      Values: { success: true },
    });
    expect(handlers.onSave).not.toHaveBeenCalled();
  });

  it("ignores a save acknowledgement from another same-origin window", () => {
    host.fire(
      COLLAB_ORIGIN,
      { MessageId: "Action_Save_Resp", Values: { success: true } },
      {} as Window,
    );
    expect(handlers.onSave).not.toHaveBeenCalled();
  });

  it("ignores malformed JSON without crashing", () => {
    expect(() => {
      host.fire(COLLAB_ORIGIN, "not-valid-json{");
    }).not.toThrow();
    expect(handlers.onLoaded).not.toHaveBeenCalled();
  });

  it("ignores unknown MessageIds without crashing", () => {
    expect(() => {
      host.fire(COLLAB_ORIGIN, {
        MessageId: "App_FutureMessage",
        Values: { whatever: 1 },
      });
    }).not.toThrow();
  });

  it("send uses the expected origin, never '*'", () => {
    bridge.send({ MessageId: "Host_PostmessageReady" });
    expect(postMessageSpy).toHaveBeenCalledTimes(1);
    const [payload, targetOrigin] = postMessageSpy.mock.calls[0];
    expect(targetOrigin).toBe(COLLAB_ORIGIN);
    expect(typeof payload).toBe("string");
    expect(JSON.parse(payload as string)).toEqual({
      MessageId: "Host_PostmessageReady",
    });
  });

  it("send serializes Reset_Access_Token with the JWT in Values.AccessToken", () => {
    bridge.send({
      MessageId: "Reset_Access_Token",
      Values: { AccessToken: "new.jwt.value" },
    });
    const [payload] = postMessageSpy.mock.calls[0];
    expect(JSON.parse(payload as string)).toEqual({
      MessageId: "Reset_Access_Token",
      Values: { AccessToken: "new.jwt.value" },
    });
  });

  it("dispose stops dispatching events and disables send", () => {
    bridge.dispose();
    host.fire(COLLAB_ORIGIN, {
      MessageId: "App_LoadingStatus",
      Values: { Status: "Document_Loaded" },
    });
    bridge.send({ MessageId: "Host_PostmessageReady" });
    expect(handlers.onLoaded).not.toHaveBeenCalled();
    expect(postMessageSpy).not.toHaveBeenCalled();
  });

  it("dispose is idempotent", () => {
    bridge.dispose();
    expect(() => bridge.dispose()).not.toThrow();
  });

  it("registers a single 'message' listener on the host window", () => {
    expect(host.addEventListener).toHaveBeenCalledTimes(1);
    expect(host.addEventListener.mock.calls[0][0]).toBe("message");
  });
});
