/**
 * Persistence half of ``NetworkWorkspace`` sync: pane-handle
 * registry (``handlePaneHandle`` / ``dispatchPerPane``), the
 * ``commitGraphs`` write path, the settings PATCH queue
 * (``persistWorkspaceSettings``), and the two effects that push a
 * fresh snapshot when live pane state diverges from what was last
 * applied (workspace-id-just-set, and the steady 500ms poll).
 * Consumes the state/refs owned by ``useNetworkWorkspaceIdentity``.
 */

import type { MutableRefObject } from "react";
import { useCallback, useEffect, useRef } from "react";
import { apiFetch } from "@/api/client";
import { stableStringify } from "@/hooks/useWorkspaceTabs";
import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import { MAX_GRAPHS } from "@/modules/network-analysis/graphsUrl";
import {
  type NetworkCommandResult,
  type NetworkPaneHandle,
} from "@/modules/network-analysis/paneHandle";
import type { SelfPushedSnapshotKeys } from "@/hooks/useSelfPushedSnapshotKeys";
import {
  parseSnapshot,
  serialiseSnapshot,
  serialiseWorkspaceSettings,
  trimStateForSnapshot,
  type NetworkSnapshot,
  type NetworkSituation,
  type NetworkWorkspaceRow,
} from "./NetworkWorkspace-snapshot";
import { useI18n } from "@/lib/i18n";

interface UseNetworkWorkspacePersistenceParams {
  initialSnapshot: NetworkSnapshot;
  graphs: NetworkSourceSelection[];
  setGraphs: (next: NetworkSourceSelection[]) => void;
  workspaceId: string | null;
  workspaceName: string | null;
  setWorkspaceName: (name: string | null) => void;
  situation: NetworkSituation | null;
  setSituation: (next: NetworkSituation | null) => void;
  situationDismissed: boolean;
  setSituationDismissed: (next: boolean) => void;
  publicationMode: { id: string } | null;
  pendingCommandsRef: MutableRefObject<Map<number, Record<string, unknown>>>;
  lastAppliedKey: string;
  setLastAppliedKey: (key: string) => void;
  incomingAppliedAtRef: MutableRefObject<number>;
  selfPushed: SelfPushedSnapshotKeys;
  lastPersistedSettingsKeyRef: MutableRefObject<string | null>;
  persistSettingsInFlightRef: MutableRefObject<boolean>;
  pendingSettingsRef: MutableRefObject<{
    key: string;
    settings: Record<string, unknown>;
  } | null>;
  paneHandlesRef: MutableRefObject<Array<NetworkPaneHandle | null>>;
  activePaneIndex: number;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
}

export function useNetworkWorkspacePersistence({
  initialSnapshot,
  graphs,
  setGraphs,
  workspaceId,
  workspaceName,
  situation,
  setSituation,
  situationDismissed,
  setSituationDismissed,
  publicationMode,
  pendingCommandsRef,
  lastAppliedKey,
  setLastAppliedKey,
  incomingAppliedAtRef,
  selfPushed,
  lastPersistedSettingsKeyRef,
  persistSettingsInFlightRef,
  pendingSettingsRef,
  paneHandlesRef,
  activePaneIndex,
  pushSnapshot,
  contextRef,
}: UseNetworkWorkspacePersistenceParams) {
  const { t: i18nT } = useI18n();
  const pushSnapshotRef = useRef(pushSnapshot);
  useEffect(() => {
    pushSnapshotRef.current = pushSnapshot;
  }, [pushSnapshot]);

  const persistWorkspaceSettings = useCallback(
    (settings: Record<string, unknown>) => {
      if (!workspaceId) return;
      const key = stableStringify(settings);
      if (key === lastPersistedSettingsKeyRef.current) return;
      pendingSettingsRef.current = { key, settings };
      if (persistSettingsInFlightRef.current) return;
      persistSettingsInFlightRef.current = true;

      void (async () => {
        while (pendingSettingsRef.current) {
          const next = pendingSettingsRef.current;
          pendingSettingsRef.current = null;
          try {
            await apiFetch<NetworkWorkspaceRow>(
              `/network/workspaces/${workspaceId}`,
              {
                method: "PATCH",
                body: JSON.stringify({ settings_json: next.settings }),
                // View settings change no data a read returns. Ending the
                // read scope here refetched every open card and cut the
                // detail panel's read off on each map click.
                preservesReads: true,
              },
            );
            lastPersistedSettingsKeyRef.current = next.key;
          } catch (err) {
            pendingSettingsRef.current = next;
            console.warn("Failed to save network workspace settings", err);
            break;
          }
        }
        persistSettingsInFlightRef.current = false;
      })();
    },
    [
      workspaceId,
      lastPersistedSettingsKeyRef,
      pendingSettingsRef,
      persistSettingsInFlightRef,
    ],
  );

  const handlePaneHandle = useCallback(
    (index: number, handle: NetworkPaneHandle | null) => {
      const list = paneHandlesRef.current;
      while (list.length <= index) list.push(null);
      list[index] = handle;
      if (handle) {
        const pending = pendingCommandsRef.current.get(index);
        if (pending) {
          pendingCommandsRef.current.delete(index);
          handle.applyCommand(pending);
        }
      }
    },
    [paneHandlesRef, pendingCommandsRef],
  );

  const dispatchPerPane = useCallback(
    async (
      index: number,
      cmd: Record<string, unknown>,
    ): Promise<NetworkCommandResult> => {
      const handle = paneHandlesRef.current[index];
      if (handle) {
        const result = await Promise.resolve(handle.applyCommand(cmd));
        return result ?? { ok: true };
      }
      pendingCommandsRef.current.set(index, cmd);
      return {
        ok: true,
        message: i18nT("Queued command until the network pane is ready"),
      };
    },
    [i18nT, paneHandlesRef, pendingCommandsRef],
  );

  const clearPendingCommands = useCallback(() => {
    pendingCommandsRef.current.clear();
  }, [pendingCommandsRef]);

  const captureSnapshot = useCallback(() => {
    const pane_states = graphs.map((_, i) => {
      const handle = paneHandlesRef.current[i];
      return handle ? trimStateForSnapshot(handle.getState()) : null;
    });
    return serialiseSnapshot(
      {
        workspace_id: workspaceId,
        graphs,
        pane_states,
        situation,
        situation_dismissed: situationDismissed,
      },
      { publicationMode },
    );
  }, [
    graphs,
    paneHandlesRef,
    publicationMode,
    situation,
    situationDismissed,
    workspaceId,
  ]);

  const commitSituation = useCallback(
    (nextSituation: NetworkSituation | null) => {
      const pane_states = graphs.map((_, i) => {
        const handle = paneHandlesRef.current[i];
        return handle ? trimStateForSnapshot(handle.getState()) : null;
      });
      const snapshot = serialiseSnapshot(
        {
          workspace_id: workspaceId,
          graphs,
          pane_states,
          situation: nextSituation,
          situation_dismissed: false,
        },
        { publicationMode },
      );
      const key = stableStringify(parseSnapshot(snapshot));
      setSituation(nextSituation);
      setSituationDismissed(false);
      setLastAppliedKey(key);
      selfPushed.markPushed(key);
      pushSnapshotRef.current?.(snapshot);
      persistWorkspaceSettings(
        serialiseWorkspaceSettings(parseSnapshot(snapshot)),
      );
    },
    [
      graphs,
      paneHandlesRef,
      persistWorkspaceSettings,
      publicationMode,
      selfPushed,
      setLastAppliedKey,
      setSituation,
      setSituationDismissed,
      workspaceId,
    ],
  );

  const commitSituationDismissed = useCallback(
    (nextDismissed: boolean) => {
      const pane_states = graphs.map((_, i) => {
        const handle = paneHandlesRef.current[i];
        return handle ? trimStateForSnapshot(handle.getState()) : null;
      });
      const snapshot = serialiseSnapshot(
        {
          workspace_id: workspaceId,
          graphs,
          pane_states,
          situation,
          situation_dismissed: nextDismissed,
        },
        { publicationMode },
      );
      const key = stableStringify(parseSnapshot(snapshot));
      setSituationDismissed(nextDismissed);
      setLastAppliedKey(key);
      selfPushed.markPushed(key);
      pushSnapshotRef.current?.(snapshot);
      persistWorkspaceSettings(
        serialiseWorkspaceSettings(parseSnapshot(snapshot)),
      );
    },
    [
      graphs,
      paneHandlesRef,
      persistWorkspaceSettings,
      publicationMode,
      selfPushed,
      setLastAppliedKey,
      setSituationDismissed,
      situation,
      workspaceId,
    ],
  );

  const commitGraphs = useCallback(
    (next: NetworkSourceSelection[]) => {
      // Capture each live pane's state so the snapshot carries
      // filters/selection — not just graph identity. Panes that
      // haven't mounted yet (e.g. the new pane just added by this
      // same commit) still have no handle; their state slot is
      // ``null`` and they'll default on next render.
      const pane_states: (Record<string, unknown> | null)[] = next.map(
        (_, i) => {
          const handle = paneHandlesRef.current[i];
          return handle ? trimStateForSnapshot(handle.getState()) : null;
        },
      );
      const snapshot = serialiseSnapshot(
        {
          workspace_id: workspaceId,
          graphs: next,
          pane_states,
          situation,
          situation_dismissed: situationDismissed,
        },
        { publicationMode },
      );
      const key = stableStringify(parseSnapshot(snapshot));
      setGraphs(next);
      setLastAppliedKey(key);
      selfPushed.markPushed(key);
      // Push OUTSIDE any state updater so we don't call setState on
      // the parent (via pushSnapshot) from inside React's commit
      // phase of this component. The parent's commitSnapshot
      // de-duplicates identical snapshots, so an over-push is safe.
      pushSnapshotRef.current?.(snapshot);
      persistWorkspaceSettings(
        serialiseWorkspaceSettings(parseSnapshot(snapshot)),
      );
    },
    [
      workspaceId,
      selfPushed,
      publicationMode,
      persistWorkspaceSettings,
      paneHandlesRef,
      setGraphs,
      setLastAppliedKey,
      situation,
      situationDismissed,
    ],
  );

  // Whenever any pane's live state diverges from the last-pushed
  // snapshot, push a new one. Captures agent-driven filter changes
  // (which happen inside ``applyCommand`` on the pane handle and
  // don't otherwise flow through ``commitGraphs``). Polls every
  // 500ms — filter changes are driven by user clicks + agent calls,
  // neither high-frequency enough to need a faster tick.
  //
  // Reads/writes ``lastAppliedKey`` via a ref alongside the state so
  // the interval's dependency list stays ``[graphs, workspaceId]``
  // — without the ref, every push would re-run the effect and
  // restart the interval.
  const lastAppliedKeyRef = useRef(lastAppliedKey);
  useEffect(() => {
    lastAppliedKeyRef.current = lastAppliedKey;
  }, [lastAppliedKey]);

  // When the auto-create finishes and sets ``workspaceId`` asynchronously,
  // push a fresh snapshot so the parent's ``workspaceRefFromState``
  // can key on a real id. Gated on ``!initialSnapshot.workspace_id``
  // to skip the case where the parent ALREADY had the id (inline
  // hydration in loadConversation) — firing this there would read
  // stale pane handles (filters not yet propagated from the
  // pending-command flush) and overwrite the just-restored state
  // with defaults.
  useEffect(() => {
    if (!workspaceId) return;
    if (initialSnapshot.workspace_id) return;
    const pane_states: (Record<string, unknown> | null)[] = graphs.map(
      (_, i) => {
        const handle = paneHandlesRef.current[i];
        return handle ? trimStateForSnapshot(handle.getState()) : null;
      },
    );
    const snapshot = serialiseSnapshot(
      {
        workspace_id: workspaceId,
        graphs,
        pane_states,
        situation,
        situation_dismissed: situationDismissed,
      },
      { publicationMode },
    );
    const key = stableStringify(parseSnapshot(snapshot));
    if (key === lastAppliedKeyRef.current) return;
    lastAppliedKeyRef.current = key;
    setLastAppliedKey(key);
    selfPushed.markPushed(key);
    pushSnapshotRef.current?.(snapshot);
    persistWorkspaceSettings(
      serialiseWorkspaceSettings(parseSnapshot(snapshot)),
    );
    // graphs/pane_states read at mount; we intentionally run this
    // ONLY when workspaceId transitions to truthy.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, persistWorkspaceSettings, situation, situationDismissed]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      // Skip pushes when any pane handle is null. This happens in a
      // narrow window while CompactOntologyPane's handleRef effect
      // re-publishes (cleanup's handleRef(null) runs before the new
      // handleRef(handle) does) — e.g. immediately after arrow-back
      // triggers an applyCommand → setFilters that changes one of
      // the handle-effect deps. A poll that lands in that window
      // reads ``null`` as the pane state, pushes a snapshot that
      // diverges from the just-restored history entry, and
      // commitSnapshot's truncate-and-append wipes the forward
      // arrow's future.
      if (paneHandlesRef.current.slice(0, graphs.length).some((h) => !h)) {
        return;
      }
      // Settle window after any incoming-snapshot application. Back
      // arrow, cold-load hydration, and agent open_workspace all
      // route through the render-phase incomingKey block which
      // triggers async propagation chains (pending applyCommand →
      // setFilters → re-render → handle rebuild) that aren't stable
      // for the first tick or two. A push in that window would
      // diverge from the restored state and truncate forward history.
      if (Date.now() - incomingAppliedAtRef.current < 1500) {
        return;
      }
      const pane_states: (Record<string, unknown> | null)[] = graphs.map(
        (_, i) => {
          const handle = paneHandlesRef.current[i];
          return handle ? trimStateForSnapshot(handle.getState()) : null;
        },
      );
      const snapshot = serialiseSnapshot(
        {
          workspace_id: workspaceId,
          graphs,
          pane_states,
          situation,
          situation_dismissed: situationDismissed,
        },
        { publicationMode },
      );
      const key = stableStringify(parseSnapshot(snapshot));
      if (key !== lastAppliedKeyRef.current) {
        lastAppliedKeyRef.current = key;
        setLastAppliedKey(key);
        selfPushed.markPushed(key);
        pushSnapshotRef.current?.(snapshot);
        persistWorkspaceSettings(
          serialiseWorkspaceSettings(parseSnapshot(snapshot)),
        );
      }
    }, 500);
    return () => window.clearInterval(interval);
  }, [
    graphs,
    workspaceId,
    selfPushed,
    publicationMode,
    persistWorkspaceSettings,
    incomingAppliedAtRef,
    paneHandlesRef,
    setLastAppliedKey,
    situation,
    situationDismissed,
  ]);

  const handleSourceChangeAt = useCallback(
    (index: number, next: NetworkSourceSelection) => {
      commitGraphs(graphs.map((g, i) => (i === index ? next : g)));
    },
    [graphs, commitGraphs],
  );

  const handleAddGraph = useCallback(() => {
    if (graphs.length >= MAX_GRAPHS) return;
    commitGraphs([...graphs, { kind: "ontology" }]);
  }, [graphs, commitGraphs]);

  const handleCloseAt = useCallback(
    (index: number) => {
      if (graphs.length <= 1) return;
      commitGraphs(graphs.filter((_, i) => i !== index));
    },
    [graphs, commitGraphs],
  );

  // Context the agent sees on every prompt build: workspace identity,
  // the full graph list, active pane, and each pane's own live state
  // (filters, selections, search, etc.) pulled from its imperative
  // handle. Clamp paneHandlesRef to ``graphs.length`` so a stale
  // handle left over after a pane close doesn't show up.
  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () => {
      const panes = graphs.map((g, i) => {
        const base =
          g.kind === "ontology"
            ? { pane_index: i, kind: "ontology" as const }
            : { pane_index: i, kind: g.kind, id: g.id, name: g.name };
        const handle = paneHandlesRef.current[i];
        return handle ? { ...base, state: handle.getState() } : base;
      });
      return {
        type: "network",
        workspace_id: workspaceId,
        workspace_name: workspaceName,
        graph_count: graphs.length,
        active_pane_index: Math.min(activePaneIndex, graphs.length - 1),
        panes,
      };
    };
    return () => {
      if (contextRef) contextRef.current = null;
    };
  }, [
    contextRef,
    workspaceId,
    workspaceName,
    graphs,
    activePaneIndex,
    paneHandlesRef,
  ]);

  return {
    handlePaneHandle,
    dispatchPerPane,
    clearPendingCommands,
    captureSnapshot,
    commitSituation,
    commitSituationDismissed,
    commitGraphs,
    handleSourceChangeAt,
    handleAddGraph,
    handleCloseAt,
  };
}
