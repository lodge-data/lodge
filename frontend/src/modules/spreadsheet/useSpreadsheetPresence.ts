import { defineSourceText } from "@/lib/i18n";
import { HocuspocusProvider } from "@hocuspocus/provider";
import { useEffect, useRef, useState } from "react";
import * as Y from "yjs";
import {
  evaluateRealtimeAuthRetry,
  resetRealtimeAuthRetryCount,
} from "@/modules/realtime/authRetry";
import { scheduleRealtimeStartupTimeout } from "@/modules/realtime/connectionDiagnostics";
import { getViewAs } from "@/api/viewAs";
import { createAssetRealtimeSession } from "@/modules/realtime/client";
import type { RealtimeConnectionStatus } from "@/modules/realtime/status";
import { useAuth } from "@/providers/AuthProvider";
import {
  normalizeSpreadsheetPresenceActivity,
  normalizeSpreadsheetPresenceSelection,
  type SpreadsheetPresenceActivity,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
} from "./presenceOverlay";

export type {
  SpreadsheetPresenceActivity,
  SpreadsheetPresencePeer,
  SpreadsheetPresenceSelection,
} from "./presenceOverlay";

export interface SpreadsheetPresenceState {
  status: RealtimeConnectionStatus;
  synced: boolean;
  hasConnected: boolean;
  document: Y.Doc | null;
  collabDocumentId: string | null;
  peers: SpreadsheetPresencePeer[];
  error: string | null;
}

export interface SpreadsheetPresenceLocalUser {
  userId: string;
  name: string;
}

const EMPTY_STATE: SpreadsheetPresenceState = {
  status: "idle",
  synced: false,
  hasConnected: false,
  document: null,
  collabDocumentId: null,
  peers: [],
  error: null,
};

// Stable color palette so peers keep the same color across reconnects
// as long as the user id stays the same.
const COLOR_PALETTE = [
  "#ef4444", // red-500
  "#f97316", // orange-500
  "#eab308", // yellow-500
  "#22c55e", // green-500
  "#06b6d4", // cyan-500
  "#3b82f6", // blue-500
  "#8b5cf6", // violet-500
  "#ec4899", // pink-500
];

function colorForUserId(userId: string): string {
  let hash = 0;
  for (let i = 0; i < userId.length; i++) {
    hash = (hash * 31 + userId.charCodeAt(i)) | 0;
  }
  return COLOR_PALETTE[Math.abs(hash) % COLOR_PALETTE.length];
}

interface PeerStateRaw {
  user?: { id?: string; name?: string; color?: string };
  selection?: SpreadsheetPresenceSelection | null;
  activity?: SpreadsheetPresenceActivity | null;
}

export function useSpreadsheetPresence(
  workspaceId: string | null,
  resetKey = 0,
  readOnly = false,
): {
  state: SpreadsheetPresenceState;
  localUser: SpreadsheetPresenceLocalUser;
  publishSelection: (selection: SpreadsheetPresenceSelection | null) => void;
  publishActivity: (activity: SpreadsheetPresenceActivity | null) => void;
} {
  const { user } = useAuth();
  const [state, setState] = useState<SpreadsheetPresenceState>(EMPTY_STATE);
  const [sessionRetryKey, setSessionRetryKey] = useState(0);
  const authRetryCountRef = useRef(0);
  const lastWorkspaceIdRef = useRef<string | null>(null);
  const providerRef = useRef<HocuspocusProvider | null>(null);
  const connectedWorkspaceRef = useRef<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    // Reset the auth retry counter when switching workspaces, so a
    // fresh workspace gets a full retry budget. The QDA hook uses
    // the same helper.
    authRetryCountRef.current = resetRealtimeAuthRetryCount(
      lastWorkspaceIdRef.current,
      workspaceId,
      authRetryCountRef.current,
    );
    lastWorkspaceIdRef.current = workspaceId;

    if (!workspaceId) {
      providerRef.current = null;
      queueMicrotask(() => {
        if (mounted.current) {
          connectedWorkspaceRef.current = null;
          setState(EMPTY_STATE);
        }
      });
      return;
    }

    // Viewing as someone joins no collaboration: a session is a change the
    // view may not make. An empty local document shows the saved workbook
    // (the mount seeds it from the workspace's stored state) and sends nothing.
    if (getViewAs()) {
      const detached = new Y.Doc();
      queueMicrotask(() => {
        if (mounted.current)
          setState({ ...EMPTY_STATE, synced: true, document: detached });
      });
      return () => detached.destroy();
    }

    const abort = new AbortController();
    let provider: HocuspocusProvider | null = null;
    let doc: Y.Doc | null = null;
    let clearStartupTimeout: (() => void) | null = null;
    const hadConnectedWorkspace = connectedWorkspaceRef.current === workspaceId;

    queueMicrotask(() => {
      if (mounted.current && !abort.signal.aborted) {
        setState((current) => ({
          status: "connecting",
          synced: false,
          hasConnected: current.hasConnected && hadConnectedWorkspace,
          document: null,
          collabDocumentId: null,
          peers: [],
          error: null,
        }));
      }
    });

    createAssetRealtimeSession({
      assetKind: "spreadsheet_workspace",
      assetId: workspaceId,
      docKey: "workbook",
      mode: readOnly ? "read" : "write",
    })
      .then((session) => {
        if (abort.signal.aborted) return;
        doc = new Y.Doc();
        provider = new HocuspocusProvider({
          url: session.ws_url,
          name: session.hocuspocus_name,
          token: session.token,
          document: doc,
          onStatus: ({ status }) => {
            if (!mounted.current || abort.signal.aborted) return;
            const nextStatus = normalizeStatus(status);
            if (nextStatus === "connected") {
              connectedWorkspaceRef.current = workspaceId;
            }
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
            if (!mounted.current || abort.signal.aborted) return;
            clearStartupTimeout?.();
            authRetryCountRef.current = 0;
            setState((current) => ({
              ...current,
              synced: true,
              document: doc,
              collabDocumentId: session.collab_document_id,
            }));
          },
          onAuthenticationFailed: ({ reason }) => {
            if (!mounted.current || abort.signal.aborted) return;
            clearStartupTimeout?.();
            // Same retry policy as QDA / transform: up to 3 retries
            // with linear backoff (500/1000/1500 ms). Beyond that
            // we surface the terminal error so the user sees realtime
            // is wedged.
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
            if (retry.retryDelayMs === null) provider?.disconnect();
            if (retry.retryDelayMs !== null) {
              window.setTimeout(() => {
                if (mounted.current && !abort.signal.aborted) {
                  setSessionRetryKey((key) => key + 1);
                }
              }, retry.retryDelayMs);
            }
          },
          onAwarenessChange: ({ states }) => {
            if (!mounted.current || abort.signal.aborted || !doc) return;
            const peers: SpreadsheetPresencePeer[] = [];
            for (const peer of states) {
              if (peer.clientId === doc.clientID) continue;
              const raw = peer as PeerStateRaw & { clientId: number };
              const userMeta = raw.user;
              if (!userMeta || typeof userMeta.id !== "string") continue;
              peers.push({
                clientId: peer.clientId,
                userId: userMeta.id,
                name:
                  typeof userMeta.name === "string" && userMeta.name
                    ? userMeta.name
                    : defineSourceText("Collaborator"),
                color:
                  typeof userMeta.color === "string"
                    ? userMeta.color
                    : colorForUserId(userMeta.id),
                selection: normalizeSpreadsheetPresenceSelection(raw.selection),
                activity: normalizeSpreadsheetPresenceActivity(raw.activity),
              });
            }
            setState((current) => ({ ...current, peers }));
          },
        });
        const meId = user?.user_id ?? String(doc.clientID);
        provider.awareness?.setLocalStateField("user", {
          id: meId,
          name: user?.display_name || defineSourceText("Collaborator"),
          color: colorForUserId(meId),
        });
        clearStartupTimeout = scheduleRealtimeStartupTimeout({
          wsUrl: session.ws_url,
          signal: abort.signal,
          onTimeout: (message) => {
            if (!mounted.current || abort.signal.aborted) return;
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
          document: doc,
          collabDocumentId: session.collab_document_id,
        }));
      })
      .catch((err) => {
        if (abort.signal.aborted || !mounted.current) return;
        setState({
          status: "disconnected",
          synced: false,
          hasConnected: false,
          document: null,
          collabDocumentId: null,
          peers: [],
          error:
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to open realtime spreadsheet"),
        });
      });

    return () => {
      abort.abort();
      clearStartupTimeout?.();
      provider?.destroy();
      doc?.destroy();
      providerRef.current = null;
    };
  }, [
    readOnly,
    resetKey,
    sessionRetryKey,
    workspaceId,
    user?.display_name,
    user?.user_id,
  ]);

  const publishSelection = (selection: SpreadsheetPresenceSelection | null) => {
    providerRef.current?.awareness?.setLocalStateField(
      "selection",
      normalizeSpreadsheetPresenceSelection(selection),
    );
  };

  const publishActivity = (activity: SpreadsheetPresenceActivity | null) => {
    providerRef.current?.awareness?.setLocalStateField(
      "activity",
      normalizeSpreadsheetPresenceActivity(activity),
    );
  };

  return {
    state,
    localUser: {
      userId: user?.user_id ?? "unknown-user",
      name: user?.display_name || defineSourceText("Collaborator"),
    },
    publishSelection,
    publishActivity,
  };
}

function normalizeStatus(status: string): RealtimeConnectionStatus {
  if (status === "connected") return "connected";
  if (status === "connecting") return "connecting";
  return "disconnected";
}
