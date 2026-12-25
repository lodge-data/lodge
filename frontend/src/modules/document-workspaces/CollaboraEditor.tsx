/**
 * Collabora Online iframe editor for document workspaces.
 *
 * The sole document-workspace editor after the BlockNote → LibreOffice
 * cutover. Every workspace is docx-backed; the WOPI host serves the
 * bytes to this iframe, and Collabora handles real-time multi-user
 * collab over its own WebSocket.
 *
 * Lifecycle:
 *   1. On mount, ``createEditSession`` mints a workspace-scoped JWT.
 *   2. We render a hidden iframe whose ``src`` is the Collabora
 *      ``cool.html`` URL with ``WOPISrc`` + ``access_token`` query
 *      params.
 *   3. Once Collabora sends ``App_LoadingStatus: Document_Loaded`` via
 *      postMessage, we fire ``pushSnapshot`` (so arrow-history records
 *      the open) and arm a refresh timer at ``access_token_ttl - 10m``.
 *   4. The refresh timer mints a fresh token via ``refreshEditSession``
 *      and sends ``Reset_Access_Token`` to the iframe. Collabora then
 *      uses the new token on every subsequent WOPI call.
 *   5. ``commandRef`` lets the agent push commands. ``force_reload``
 *      destroys + remounts the iframe (used when the agent has just
 *      written to the doc out-of-band via the UNO sidecar).
 */

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";

import {
  createEditSession,
  refreshEditSession,
  type EditSessionRead,
} from "@/modules/document-workspaces/api";
import {
  attachCollaboraBridge,
  type CollaboraBridge,
} from "@/modules/document-workspaces/collaboraPostMessage";
import type { WorkspaceCommandHandler } from "@/modules/research-agent/workspaceCommandTypes";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { buildCollaboraIframeSrc } from "./collaboraLocale";

interface CollaboraEditorProps {
  workspaceId: string;
  viewOnly?: boolean;
  saveRef?: MutableRefObject<(() => Promise<void>) | null>;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

type SessionState =
  | { kind: "loading" }
  | { kind: "ready"; session: EditSessionRead; reloadKey: number }
  | { kind: "error"; message: LocalizedText };

// Refresh the access token this many ms before it expires. Collabora's
// own refresh window is a few minutes; 10 min gives us ample margin
// even if the user's network is flaky during the mint roundtrip.
const REFRESH_LEAD_MS = 10 * 60 * 1000;

// Floor for the refresh timer. If the TTL would put us inside this
// window we re-mint immediately so we don't fire a setTimeout(<0).
const MIN_REFRESH_DELAY_MS = 5_000;

export function CollaboraEditor({
  workspaceId,
  viewOnly = false,
  saveRef,
  commandRef,
  contextRef,
  pushSnapshot,
}: CollaboraEditorProps) {
  const { locale, t: i18nT } = useI18n();
  const [state, setState] = useState<SessionState>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [editorReady, setEditorReady] = useState(false);
  const [slowLoading, setSlowLoading] = useState(false);
  const loadTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const bridgeRef = useRef<CollaboraBridge | null>(null);
  const loadedRef = useRef(false);
  const pendingSaveRef = useRef<{
    promise: Promise<void>;
    finish: (error?: Error) => void;
  } | null>(null);
  const finishSave = useCallback((error?: Error) => {
    pendingSaveRef.current?.finish(error);
    pendingSaveRef.current = null;
  }, []);

  useEffect(() => {
    if (!saveRef) return;
    saveRef.current = () => {
      if (!loadedRef.current || !bridgeRef.current || viewOnly) {
        return Promise.reject(new Error(i18nT("Document editor is not ready")));
      }
      if (pendingSaveRef.current) return pendingSaveRef.current.promise;
      let finish!: (error?: Error) => void;
      const promise = new Promise<void>((resolve, reject) => {
        const timer = setTimeout(
          () => finishSave(new Error(i18nT("Document save timed out"))),
          30_000,
        );
        finish = (error) => {
          clearTimeout(timer);
          if (error) reject(error);
          else resolve();
        };
      });
      pendingSaveRef.current = { promise, finish };
      bridgeRef.current.send({
        MessageId: "Action_Save",
        Values: { DontTerminateEdit: true, Notify: true },
      });
      return promise;
    };
    return () => {
      saveRef.current = null;
      finishSave(new Error(i18nT("Document editor closed before saving")));
    };
  }, [saveRef, viewOnly, finishSave, i18nT]);

  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // ---- 1. Mount: fetch the edit session. ------------------------------
  useEffect(() => {
    let cancelled = false;
    loadedRef.current = false;
    setEditorReady(false);
    setSlowLoading(false);
    setState({ kind: "loading" });
    createEditSession(workspaceId, { viewOnly })
      .then((session) => {
        if (cancelled) return;
        setState({ kind: "ready", session, reloadKey: 0 });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setState({
          kind: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to open the document editor"),
        });
      });
    return () => {
      cancelled = true;
      finishSave(new Error(i18nT("Document editor closed before saving")));
      if (loadTimerRef.current) clearTimeout(loadTimerRef.current);
      if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
      bridgeRef.current?.dispose();
    };
  }, [workspaceId, viewOnly, attempt, finishSave, i18nT]);

  // ---- 2. Arm the postMessage bridge when the iframe mounts. ----------
  const attachBridge = useCallback(
    (session: EditSessionRead) => {
      const iframe = iframeRef.current;
      if (!iframe) return;
      const expectedOrigin = new URL(session.cool_url).origin;
      bridgeRef.current?.dispose();
      bridgeRef.current = attachCollaboraBridge({
        iframeWindow: iframe.contentWindow,
        expectedOrigin,
        handlers: {
          onLoaded: () => {
            if (loadedRef.current) return;
            loadedRef.current = true;
            setEditorReady(true);
            if (loadTimerRef.current) clearTimeout(loadTimerRef.current);
            pushSnapshot?.({ workspace_id: workspaceId });
            armRefreshTimer(session);
          },
          onSave: (success) =>
            finishSave(
              success ? undefined : new Error(i18nT("Failed to save document")),
            ),
          onError: (message) => {
            loadedRef.current = false;
            if (loadTimerRef.current) clearTimeout(loadTimerRef.current);
            bridgeRef.current?.dispose();
            finishSave(new Error(message));
            setState({ kind: "error", message });
          },
        },
      });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [workspaceId, pushSnapshot, finishSave, i18nT],
  );

  // ---- 3. Refresh timer: mint a new token before exp - 10m. -----------
  const armRefreshTimer = useCallback(
    (session: EditSessionRead) => {
      if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
      const now = Date.now();
      // ``access_token_ttl`` is an absolute deadline (ms since epoch).
      const fireAt = Math.max(
        session.access_token_ttl - REFRESH_LEAD_MS,
        now + MIN_REFRESH_DELAY_MS,
      );
      const delay = Math.max(fireAt - now, MIN_REFRESH_DELAY_MS);
      refreshTimerRef.current = setTimeout(() => {
        void doRefresh();
      }, delay);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [workspaceId, viewOnly],
  );

  const doRefresh = useCallback(async () => {
    try {
      const fresh = await refreshEditSession(workspaceId, { viewOnly });
      bridgeRef.current?.send({
        MessageId: "Reset_Access_Token",
        Values: { AccessToken: fresh.access_token },
      });
      armRefreshTimer(fresh);
    } catch {
      // Refresh failed — let the existing token ride; if it expires
      // mid-session Collabora will surface its own error. The next
      // user interaction (or full remount) will re-attempt.
    }
  }, [workspaceId, viewOnly, armRefreshTimer]);

  // ---- 4. Agent commands: force_reload remounts the iframe. -----------
  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = (command: Record<string, unknown>) => {
      if (command?.force_reload) {
        loadedRef.current = false;
        setEditorReady(false);
        setSlowLoading(false);
        setState((prev) =>
          prev.kind === "ready"
            ? { ...prev, reloadKey: prev.reloadKey + 1 }
            : prev,
        );
      }
    };
    return () => {
      commandRef.current = null;
    };
  }, [commandRef]);

  // ---- 5. Expose context to the agent. --------------------------------
  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () => ({
      type: "document_workspace",
      workspace_id: workspaceId,
    });
    return () => {
      contextRef.current = null;
    };
  }, [contextRef, workspaceId]);

  // ---- 6. Tear down the bridge + timer on unmount. --------------------
  useEffect(() => {
    return () => {
      bridgeRef.current?.dispose();
      bridgeRef.current = null;
      if (refreshTimerRef.current) {
        clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      if (loadTimerRef.current) clearTimeout(loadTimerRef.current);
    };
  }, []);

  // ---- 7. Render ------------------------------------------------------
  if (state.kind === "loading") {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Opening document…")}
      </div>
    );
  }
  if (state.kind === "error") {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-sm text-destructive">
        <p>{i18nT("Failed to open the document editor.")}</p>
        <p className="text-xs text-muted-foreground">{i18nT(state.message)}</p>
        <button
          type="button"
          className="rounded border px-3 py-1 text-foreground"
          onClick={() => setAttempt((value) => value + 1)}
        >
          {i18nT("Try again")}
        </button>
      </div>
    );
  }

  const { session, reloadKey } = state;
  const iframeSrc = buildCollaboraIframeSrc(session, locale);
  return (
    <div className="relative h-full min-h-0 w-full">
      <iframe
        key={`${session.access_token.slice(0, 16)}-${reloadKey}`}
        ref={(node) => {
          iframeRef.current = node;
          if (node) attachBridge(session);
        }}
        src={iframeSrc}
        title={i18nT("Document editor")}
        onLoad={() => {
          bridgeRef.current?.send({ MessageId: "Host_PostmessageReady" });
          if (loadTimerRef.current) clearTimeout(loadTimerRef.current);
          if (!loadedRef.current)
            loadTimerRef.current = setTimeout(() => {
              setSlowLoading(true);
            }, 45_000);
        }}
        className="h-full w-full border-0"
        // Restrict the iframe's capabilities to what Collabora actually
        // needs. ``allow-same-origin`` is required so the WOPI fetches
        // carry the Lodge session cookie; ``allow-scripts`` is required
        // for the editor JS to run; ``allow-forms`` for the in-editor
        // forms (find/replace dialog); ``allow-downloads`` so the user
        // can export. We do NOT grant ``allow-top-navigation`` so a
        // compromised Collabora can't pivot the whole window.
        sandbox="allow-same-origin allow-scripts allow-forms allow-downloads allow-popups allow-popups-to-escape-sandbox"
      />
      {!editorReady && (
        <div
          role="status"
          className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-background text-sm text-muted-foreground"
        >
          {slowLoading
            ? i18nT("This document is taking longer to open.")
            : i18nT("Opening document…")}
          {slowLoading && (
            <button
              type="button"
              className="rounded border px-3 py-1 text-foreground"
              onClick={() => setAttempt((value) => value + 1)}
            >
              {i18nT("Try again")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
