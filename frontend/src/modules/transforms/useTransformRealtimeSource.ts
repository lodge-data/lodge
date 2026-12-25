import { defineSourceText } from "@/lib/i18n";
import { HocuspocusProvider } from "@hocuspocus/provider";
import { useCallback, useEffect, useRef, useState } from "react";
import { getViewAs } from "@/api/viewAs";
import {
  evaluateRealtimeAuthRetry,
  resetRealtimeAuthRetryCount,
} from "@/modules/realtime/authRetry";
import { scheduleRealtimeStartupTimeout } from "@/modules/realtime/connectionDiagnostics";
import type { RealtimeConnectionStatus } from "@/modules/realtime/status";
import { replaceYText } from "@/modules/realtime/yText";
import { useAuth } from "@/providers/AuthProvider";
import { createTransformRealtimeSession } from "./api";
import * as Y from "yjs";

export interface TransformRealtimePeer {
  clientId: number;
  name: string;
  cursor: { anchor: number; head: number } | null;
}

export interface TransformRealtimeSourceState {
  status: RealtimeConnectionStatus;
  synced: boolean;
  hasConnected: boolean;
  source: string;
  peers: TransformRealtimePeer[];
  collabDocumentId: string | null;
  error: string | null;
}

const SOURCE_TEXT_KEY = "source_code";

export function useTransformRealtimeSource({
  transformId,
  initialSource,
  readOnly,
}: {
  transformId: string | null;
  initialSource: string;
  readOnly: boolean;
}) {
  const { user } = useAuth();
  const [state, setState] = useState<TransformRealtimeSourceState>({
    status: "idle",
    synced: false,
    hasConnected: false,
    source: initialSource,
    peers: [],
    collabDocumentId: null,
    error: null,
  });
  const [sessionRetryKey, setSessionRetryKey] = useState(0);
  const authRetryCountRef = useRef(0);
  const lastTransformIdRef = useRef<string | null>(null);
  const providerRef = useRef<HocuspocusProvider | null>(null);
  const ytextRef = useRef<Y.Text | null>(null);
  const sourceRef = useRef(initialSource);
  const initialSourceRef = useRef(initialSource);
  const connectedTransformRef = useRef<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    authRetryCountRef.current = 0;
  }, [transformId]);

  useEffect(() => {
    initialSourceRef.current = initialSource;
    sourceRef.current = initialSource;
    queueMicrotask(() => {
      if (mounted.current) {
        setState((current) => ({
          ...current,
          source: initialSource,
        }));
      }
    });
  }, [initialSource]);

  useEffect(() => {
    authRetryCountRef.current = resetRealtimeAuthRetryCount(
      lastTransformIdRef.current,
      transformId,
      authRetryCountRef.current,
    );
    lastTransformIdRef.current = transformId;
    // Viewing as someone joins no collaboration (a session is a change the
    // view may not make): the saved source shows as it is.
    if (!transformId || getViewAs()) {
      queueMicrotask(() => {
        if (mounted.current) {
          connectedTransformRef.current = null;
          setState({
            status: "idle",
            synced: false,
            hasConnected: false,
            source: initialSourceRef.current,
            peers: [],
            collabDocumentId: null,
            error: null,
          });
        }
      });
      return;
    }

    const abort = new AbortController();
    let provider: HocuspocusProvider | null = null;
    let doc: Y.Doc | null = null;
    let clearStartupTimeout: (() => void) | null = null;
    const hadConnectedTransform = connectedTransformRef.current === transformId;
    queueMicrotask(() => {
      if (mounted.current && !abort.signal.aborted) {
        setState((current) => ({
          status: "connecting",
          synced: false,
          hasConnected: current.hasConnected && hadConnectedTransform,
          source: initialSourceRef.current,
          peers: [],
          collabDocumentId: null,
          error: null,
        }));
      }
    });

    createTransformRealtimeSession({
      transformId,
      mode: readOnly ? "read" : "write",
    })
      .then((session) => {
        if (abort.signal.aborted) return;
        doc = new Y.Doc();
        const ytext = doc.getText(SOURCE_TEXT_KEY);
        ytextRef.current = ytext;
        sourceRef.current = initialSourceRef.current;

        const updateSource = () => {
          const next = ytext.toString();
          sourceRef.current = next;
          if (mounted.current) {
            setState((current) => ({ ...current, source: next }));
          }
        };
        ytext.observe(updateSource);

        provider = new HocuspocusProvider({
          url: session.ws_url,
          name: session.hocuspocus_name,
          token: session.token,
          document: doc,
          onStatus: ({ status }) => {
            if (!mounted.current) return;
            const nextStatus = normalizeStatus(status);
            if (nextStatus === "connected") clearStartupTimeout?.();
            if (nextStatus === "connected")
              connectedTransformRef.current = transformId;
            setState((current) => ({
              ...current,
              status: nextStatus,
              hasConnected:
                nextStatus === "connected" ? true : current.hasConnected,
              synced: nextStatus === "connected" ? current.synced : false,
              error: nextStatus === "connected" ? null : current.error,
            }));
          },
          onSynced: () => {
            clearStartupTimeout?.();
            authRetryCountRef.current = 0;
            // The realtime server seeds empty transform Y.Text from
            // CollabDocument.materialized_text on load. Do not also
            // insert from every client here: when multiple browsers
            // open a never-before-loaded transform together, each
            // client can observe an empty Y.Text and append the saved
            // source, duplicating the transform body. If a legacy or
            // not-yet-seeded room is still empty, keep the DB source
            // visible locally and let the first edit replace the empty
            // Y.Text with the full editor content.
            if (ytext.length === 0 && initialSourceRef.current.length > 0) {
              sourceRef.current = initialSourceRef.current;
              if (mounted.current) {
                setState((current) => ({
                  ...current,
                  source: initialSourceRef.current,
                }));
              }
            } else {
              updateSource();
            }
            if (mounted.current) {
              setState((current) => ({
                ...current,
                synced: true,
                collabDocumentId: session.collab_document_id,
              }));
            }
          },
          onAuthenticationFailed: ({ reason }) => {
            if (!mounted.current) return;
            clearStartupTimeout?.();
            const retry = evaluateRealtimeAuthRetry(
              authRetryCountRef.current,
              reason,
            );
            authRetryCountRef.current = retry.nextFailureCount;
            setState((current) => ({
              ...current,
              status: "disconnected",
              synced: false,
              hasConnected: current.hasConnected,
              error: retry.terminalError,
            }));
            if (retry.retryDelayMs !== null) {
              window.setTimeout(() => {
                if (mounted.current && !abort.signal.aborted) {
                  setSessionRetryKey((key) => key + 1);
                }
              }, retry.retryDelayMs);
            }
          },
          onAwarenessChange: ({ states }) => {
            if (!mounted.current || !doc) return;
            setState((current) => ({
              ...current,
              peers: states
                .filter((peer) => peer.clientId !== doc?.clientID)
                .map((peer) => ({
                  clientId: peer.clientId,
                  name: readPeerName(peer.user),
                  cursor: readCursor(peer.cursor),
                })),
            }));
          },
        });
        provider.awareness?.setLocalStateField("user", {
          id: user?.user_id ?? String(doc.clientID),
          name: user?.display_name || defineSourceText("Collaborator"),
        });
        provider.awareness?.setLocalStateField("cursor", {
          anchor: 0,
          head: 0,
        });
        clearStartupTimeout = scheduleRealtimeStartupTimeout({
          wsUrl: session.ws_url,
          signal: abort.signal,
          onTimeout: (message) => {
            if (!mounted.current) return;
            setState((current) => ({
              ...current,
              status: "disconnected",
              synced: false,
              error: message,
            }));
          },
        });
        providerRef.current = provider;
        setState((current) => ({
          ...current,
          collabDocumentId: session.collab_document_id,
        }));
      })
      .catch((err) => {
        if (abort.signal.aborted || !mounted.current) return;
        setState((current) => ({
          ...current,
          status: "disconnected",
          synced: false,
          hasConnected: current.hasConnected,
          error:
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to open realtime transform source"),
        }));
      });

    return () => {
      abort.abort();
      clearStartupTimeout?.();
      provider?.destroy();
      doc?.destroy();
      providerRef.current = null;
      ytextRef.current = null;
    };
  }, [readOnly, sessionRetryKey, transformId, user?.display_name, user?.user_id]);

  const setSource = useCallback((next: string) => {
    if (readOnly) return;
    const ytext = ytextRef.current;
    if (!ytext) {
      sourceRef.current = next;
      setState((current) => ({ ...current, source: next }));
      return;
    }
    sourceRef.current = next;
    replaceYText(ytext, ytext.toString(), next);
  }, [readOnly]);

  const resetSourceFromServer = useCallback((next: string) => {
    const ytext = ytextRef.current;
    if (ytext) {
      replaceYText(ytext, ytext.toString(), next);
    }
    sourceRef.current = next;
    initialSourceRef.current = next;
    setState((current) => ({
      ...current,
      status: current.status === "idle" ? "idle" : "connecting",
      synced: false,
      source: next,
      peers: [],
      error: null,
    }));
    setSessionRetryKey((key) => key + 1);
  }, []);

  const publishCursor = useCallback((anchor: number, head: number) => {
    providerRef.current?.awareness?.setLocalStateField("cursor", {
      anchor,
      head,
    });
  }, []);

  return {
    ...state,
    sourceRef,
    setSource,
    resetSourceFromServer,
    publishCursor,
  };
}

function normalizeStatus(status: string): RealtimeConnectionStatus {
  if (status === "connected") return "connected";
  if (status === "connecting") return "connecting";
  return "disconnected";
}

function readPeerName(value: unknown): string {
  if (!value || typeof value !== "object") return "Collaborator";
  const user = value as { name?: unknown };
  return typeof user.name === "string" && user.name.trim()
    ? user.name
    : "Collaborator";
}

function readCursor(value: unknown): { anchor: number; head: number } | null {
  if (!value || typeof value !== "object") return null;
  const cursor = value as { anchor?: unknown; head?: unknown };
  if (typeof cursor.anchor !== "number" || typeof cursor.head !== "number") {
    return null;
  }
  return { anchor: cursor.anchor, head: cursor.head };
}
