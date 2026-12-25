/**
 * Typed bridge to Collabora Online's iframe ``postMessage`` protocol.
 *
 * Collabora exposes a small message surface that lets the embedder
 * (Lodge) coordinate with the editor without breaking the iframe
 * boundary. The contract is documented at
 * https://sdk.collaboraonline.com/docs/postmessage_api.html ; this
 * module covers only the slice the CollaboraEditor needs.
 *
 * Outgoing (Lodge → iframe):
 *   - ``Host_PostmessageReady`` — handshake; Collabora won't send any
 *     events until it sees this.
 *   - ``Action_Save`` — force a save (used by the toolbar Save button).
 *   - ``Action_Close`` — politely tear down the editor.
 *   - ``Reset_Access_Token`` — hand Collabora a fresh JWT mid-session.
 *
 * Incoming (iframe → Lodge):
 *   - ``App_LoadingStatus`` with Values.Status === "Document_Loaded" —
 *     editor is ready; arm the refresh timer + fire onLoaded.
 *   - ``Action_Save_Resp`` — Collabora confirms a save completed.
 *   - ``Doc_ModifiedStatus`` — dirty flag for the surrounding meta bar.
 *   - ``Action_Close`` — Collabora wants out (file menu Close).
 *   - ``Action_LoadingError`` — fatal load failure; show error UI.
 *
 * Origin gating: we only act on messages whose ``event.origin`` matches
 * the iframe's ``src`` origin. Cross-origin postMessages from an
 * unrelated tab are silently dropped — defense against a malicious
 * page that opens Lodge in a popup and tries to drive the editor.
 */

export type CollaboraOutgoingMessage =
  | { MessageId: "Host_PostmessageReady" }
  | {
      MessageId: "Action_Save";
      Values: { DontTerminateEdit: boolean; Notify?: boolean };
    }
  | { MessageId: "Action_Close"; Values?: Record<string, never> }
  | { MessageId: "Reset_Access_Token"; Values: { AccessToken: string } };

export type CollaboraIncomingMessage =
  | {
      MessageId: "App_LoadingStatus";
      Values: { Status: "Document_Loading" | "Document_Loaded" | "Failed" };
    }
  | { MessageId: "Action_Save_Resp"; Values: { success: boolean } }
  | { MessageId: "Doc_ModifiedStatus"; Values: { Modified: boolean } }
  | { MessageId: "Action_Close" }
  | { MessageId: "Action_LoadingError"; Values: { errorMsg: string } }
  // Permissive catchall so unknown future messages don't crash callers.
  | { MessageId: string; Values?: Record<string, unknown> };

export interface CollaboraBridgeHandlers {
  /** Fired once on Document_Loaded. Idempotent — Collabora occasionally
   * re-emits Loading→Loaded on reconnect, so callers de-dupe internally
   * if they care. */
  onLoaded?: () => void;
  /** Fired on every save the editor confirms (autosave + explicit Save). */
  onSave?: (success: boolean) => void;
  /** Fired when Collabora's dirty flag changes. */
  onModifiedChange?: (modified: boolean) => void;
  /** Fired on file-menu Close. */
  onClose?: () => void;
  /** Fired on Action_LoadingError. Includes Collabora's own error string. */
  onError?: (message: string) => void;
}

export interface CollaboraBridge {
  /** Tear down the message listener. Idempotent. */
  dispose: () => void;
  /** Send an outgoing message to the iframe. No-op if disposed. */
  send: (message: CollaboraOutgoingMessage) => void;
}

/**
 * Attach a typed message bridge between the host page and a Collabora
 * iframe. Pass the iframe's content window (``ref.current?.contentWindow``)
 * and the expected origin (typically ``new URL(coolUrl).origin``).
 *
 * ``hostWindow`` defaults to ``globalThis.window`` — the actual browser
 * window the iframe lives inside — but accepts an explicit value so unit
 * tests can inject a mock without needing a jsdom/happy-dom environment.
 */
export function attachCollaboraBridge(options: {
  iframeWindow: Window | null;
  expectedOrigin: string;
  handlers: CollaboraBridgeHandlers;
  hostWindow?: Pick<Window, "addEventListener" | "removeEventListener">;
}): CollaboraBridge {
  const { iframeWindow, expectedOrigin, handlers } = options;
  const host =
    options.hostWindow ??
    (typeof globalThis !== "undefined" && "window" in globalThis
      ? (globalThis as { window: Window }).window
      : null);
  let disposed = false;

  const send = (message: CollaboraOutgoingMessage) => {
    if (disposed) return;
    if (!iframeWindow) return;
    // ``targetOrigin`` MUST be the iframe's origin (not "*") so a
    // navigated-away iframe doesn't leak our access tokens to whatever
    // page replaced it. Reset_Access_Token in particular contains the
    // fresh JWT in plaintext.
    iframeWindow.postMessage(JSON.stringify(message), expectedOrigin);
  };

  const onMessage = (event: MessageEvent) => {
    if (disposed) return;
    if (event.origin !== expectedOrigin || event.source !== iframeWindow)
      return;
    // Collabora wraps payloads as JSON strings; tolerate object form too
    // in case a future protocol revision drops the encoding step.
    let parsed: CollaboraIncomingMessage | null = null;
    try {
      if (typeof event.data === "string") {
        parsed = JSON.parse(event.data) as CollaboraIncomingMessage;
      } else if (event.data && typeof event.data === "object") {
        parsed = event.data as CollaboraIncomingMessage;
      }
    } catch {
      return;
    }
    if (!parsed || typeof parsed.MessageId !== "string") return;
    dispatch(parsed, handlers);
  };

  host?.addEventListener("message", onMessage as EventListener);

  return {
    dispose: () => {
      if (disposed) return;
      disposed = true;
      host?.removeEventListener("message", onMessage as EventListener);
    },
    send,
  };
}

function dispatch(
  message: CollaboraIncomingMessage,
  handlers: CollaboraBridgeHandlers,
): void {
  switch (message.MessageId) {
    case "App_LoadingStatus": {
      const values = (message as { Values?: { Status?: string } }).Values;
      if (values?.Status === "Document_Loaded") handlers.onLoaded?.();
      if (values?.Status === "Failed")
        handlers.onError?.("Document failed to load");
      return;
    }
    case "Action_Save_Resp": {
      const values = (message as { Values?: { success?: boolean } }).Values;
      handlers.onSave?.(Boolean(values?.success));
      return;
    }
    case "Doc_ModifiedStatus": {
      const values = (message as { Values?: { Modified?: boolean } }).Values;
      handlers.onModifiedChange?.(Boolean(values?.Modified));
      return;
    }
    case "Action_Close": {
      handlers.onClose?.();
      return;
    }
    case "Action_LoadingError": {
      const values = (message as { Values?: { errorMsg?: string } }).Values;
      handlers.onError?.(values?.errorMsg || "Document failed to load");
      return;
    }
    default:
      // Unknown messages: silently ignore. Collabora ships new MessageIds
      // between versions; we don't want a forward-version surface change
      // to crash an editor mount.
      return;
  }
}
