/**
 * Establishes ``NetworkWorkspace``'s identity: the backing
 * ``NetworkWorkspace`` row (auto-create when opened without one,
 * hydrate settings when opened with one) and the arrow-replay
 * resync (``initialData`` diverging from the last-applied snapshot).
 * Owns the state + refs that ``useNetworkWorkspacePersistence``
 * reads/writes to keep the two halves of the sync story — "what did
 * we last apply" and "what do we push next" — on the same objects.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { useSelfPushedSnapshotKeys } from "@/hooks/useSelfPushedSnapshotKeys";
import { stableStringify } from "@/hooks/useWorkspaceTabs";
import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import { UUID_RE } from "@/modules/network-analysis/graphsUrl";
import { type NetworkPaneHandle } from "@/modules/network-analysis/paneHandle";
import {
  hasSnapshotViewState,
  parseSnapshot,
  paneStateToCommand,
  serialiseWorkspaceSettings,
  type NetworkWorkspaceRow,
} from "./NetworkWorkspace-snapshot";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

interface UseNetworkWorkspaceIdentityParams {
  initialData: Record<string, unknown> | null;
  projectId: string | null | undefined;
}

export function useNetworkWorkspaceIdentity({
  initialData,
  projectId,
}: UseNetworkWorkspaceIdentityParams) {
  const [workspaceName, setWorkspaceName] = useState<string | null>(null);
  const shouldHydrateFromWorkspaceSettingsRef = useRef(
    !hasSnapshotViewState(initialData),
  );

  const initialSnapshot = useMemo(
    () => parseSnapshot(initialData),
    [initialData],
  );
  const [graphs, setGraphs] = useState<NetworkSourceSelection[]>(
    initialSnapshot.graphs,
  );
  const [workspaceId, setWorkspaceId] = useState<string | null>(
    initialSnapshot.workspace_id,
  );
  const [situation, setSituation] = useState(initialSnapshot.situation);
  const [situationDismissed, setSituationDismissed] = useState(
    initialSnapshot.situation_dismissed,
  );
  // ``publicationMode`` captures whether THIS workspace was opened
  // from a published artifact (chat-seeded publication mode), as
  // opposed to a regular workspace where a user temporarily picked a
  // publication for one pane. The two are visually similar but their
  // snapshot identity differs: publication-mode chats key snapshots
  // under (publication, pub_id) so multiple chats viewing the same
  // artifact share an arrow history; regular workspaces key under
  // their own (network, workspace_id). Mixing the two would cause
  // ``ResearchView`` to overwrite a regular workspace's state with
  // an unrelated chat's snapshot every time the user picked a
  // publication mid-session.
  const publicationMode = useMemo<{ id: string } | null>(() => {
    if (
      typeof initialData?.kind === "string" &&
      initialData.kind === "publication" &&
      typeof initialData?.publication_id === "string" &&
      UUID_RE.test(initialData.publication_id)
    ) {
      return { id: initialData.publication_id };
    }
    return null;
  }, [initialData]);

  // Pending per-pane dispatches that arrived before their pane's
  // handle was mounted. Keyed by pane index. Two sources feed this:
  //
  //   - Agent command: ``action=add_pane`` bundled with
  //     ``center_entity_id`` — the new pane's handle doesn't exist
  //     at dispatch time, so we queue and flush on publish.
  //   - Snapshot rehydrate: on mount + every time ``initialData``
  //     changes, each pane's saved state from the snapshot is queued
  //     as an applyCommand so close+reopen restores filters.
  const pendingCommandsRef = useRef<Map<number, Record<string, unknown>>>(
    new Map(),
  );

  // Arrow-replay pushes a prior snapshot back down via ``initialData``.
  // ``lastAppliedKey`` tracks the last snapshot we mirrored; when the
  // parent's key diverges we resync during render (React's official
  // "derive state from props" pattern). Normal user writes update the
  // key themselves so this branch doesn't fight the commit path.
  const [lastAppliedKey, setLastAppliedKey] = useState(() =>
    stableStringify(initialSnapshot),
  );

  // Timestamp of the most recent incoming-snapshot application
  // (cold-load hydration, arrow-back, agent open_workspace). The
  // poll below consults this to honor a settle window before pushing.
  const incomingAppliedAtRef = useRef<number>(0);

  // Echo-cancel snapshot round-trips so the rehydrate effect doesn't
  // replay our own pushes as if they were arrow-back / agent
  // ``open_workspace`` events. Keying every push and consuming the
  // match on the receive side keeps user state from being clobbered
  // by lagged-by-one-tick round-trips. See ``useSelfPushedSnapshotKeys``
  // for the why.
  const selfPushed = useSelfPushedSnapshotKeys();
  const lastPersistedSettingsKeyRef = useRef<string | null>(null);
  const persistSettingsInFlightRef = useRef(false);
  const pendingSettingsRef = useRef<{
    key: string;
    settings: Record<string, unknown>;
  } | null>(null);

  // Imperative handles published by each mounted pane. Indexed by
  // pane position in ``graphs``. The agent dispatcher reaches into
  // individual panes through this array; contextRef aggregates
  // per-pane getState() results so the chat prompt carries the full
  // live view (filters, selections, search state, per-pane).
  const paneHandlesRef = useRef<Array<NetworkPaneHandle | null>>([]);
  const [activePaneIndex, setActivePaneIndex] = useState(0);

  const incomingKey = stableStringify(initialSnapshot);
  // Local graph changes update ``lastAppliedKey`` before the parent has
  // echoed the new snapshot back through ``initialData``. Comparing the
  // incoming key to that local-applied key makes the still-old prop look like
  // an arrow restore and immediately undoes the user's change. Track the prop
  // stream independently: only a genuinely new incoming snapshot may
  // rehydrate controlled workspace state.
  const lastRenderedIncomingKeyRef = useRef(incomingKey);
  const lastIncomingKeyRef = useRef(incomingKey);
  if (incomingKey !== lastRenderedIncomingKeyRef.current) {
    lastRenderedIncomingKeyRef.current = incomingKey;
    setLastAppliedKey(incomingKey);
    setGraphs(initialSnapshot.graphs);
    setWorkspaceId(initialSnapshot.workspace_id);
    setSituation(initialSnapshot.situation);
    setSituationDismissed(initialSnapshot.situation_dismissed);
  }

  useEffect(() => {
    if (incomingKey === lastIncomingKeyRef.current) return;
    lastIncomingKeyRef.current = incomingKey;
    shouldHydrateFromWorkspaceSettingsRef.current =
      !hasSnapshotViewState(initialData);
    // Arrow-back's pending-command chain (applyCommand → setFilters →
    // re-render → handle rebuild) spans multiple ticks, and a poll
    // sampled mid-chain would read pane state that no longer matches
    // the restored history entry. The push that followed would
    // diverge from the restored snapshot and trigger
    // commitSnapshot's truncate-and-append path, wiping the forward
    // arrow's future. Record the apply time so the poll can skip a
    // few ticks while the chain settles.
    incomingAppliedAtRef.current = Date.now();
  }, [incomingKey, initialData]);

  // Seed the pending-dispatch queue with each pane's restored state
  // so when a pane mounts its handle, ``handlePaneHandle`` flushes
  // the command and the pane rehydrates to the exact saved view
  // (filters, metrics, selection). Keyed by ``incomingKey`` so
  // every fresh ``initialData`` push re-seeds the queue.
  useEffect(() => {
    // If this incomingKey is one we just pushed up (round-trip from
    // the parent's storage), don't replay it — the user state
    // already matches the snapshot, and replaying with a stale-by-
    // one-tick state would clobber an in-flight user selection.
    if (selfPushed.consumePushed(incomingKey)) {
      return;
    }
    pendingCommandsRef.current.clear();
    initialSnapshot.pane_states.forEach((state, i) => {
      const cmd = paneStateToCommand(state);
      if (cmd) pendingCommandsRef.current.set(i, cmd);
      // If the pane is already mounted (e.g. arrow-back to a prior
      // snapshot of the same graphs), apply immediately; otherwise
      // the pending queue covers it.
      const handle = paneHandlesRef.current[i];
      if (handle && cmd) handle.applyCommand(cmd);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incomingKey]);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    (async () => {
      try {
        const ws = await apiFetch<NetworkWorkspaceRow>(
          `/network/workspaces/${workspaceId}`,
        );
        if (cancelled) return;
        setWorkspaceName(ws.name);
        const settings = ws.settings_json;
        if (settings && typeof settings === "object") {
          const key = stableStringify(settings);
          lastPersistedSettingsKeyRef.current = key;
          if (shouldHydrateFromWorkspaceSettingsRef.current) {
            shouldHydrateFromWorkspaceSettingsRef.current = false;
            const restored = parseSnapshot({
              ...settings,
              workspace_id: workspaceId,
            });
            const restoredKey = stableStringify(restored);
            setGraphs(restored.graphs);
            setWorkspaceId(workspaceId);
            setSituation(restored.situation);
            setSituationDismissed(restored.situation_dismissed);
            setLastAppliedKey(restoredKey);
            incomingAppliedAtRef.current = Date.now();
            pendingCommandsRef.current.clear();
            restored.pane_states.forEach((state, i) => {
              const cmd = paneStateToCommand(state);
              if (cmd) pendingCommandsRef.current.set(i, cmd);
              const handle = paneHandlesRef.current[i];
              if (handle && cmd) handle.applyCommand(cmd);
            });
          }
        }
      } catch {
        // Best-effort header polish — tolerate a deleted workspace.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  // Auto-create a ``NetworkWorkspace`` row when the panel is open
  // without one. Without this, picker-opened workspaces (or agent
  // ``open_workspace: "network"`` calls that arrive before a
  // workspace exists) have no artifact to pin the ``current_workspace``
  // pointer to — so the snapshot stack can't save, and closing +
  // reopening the conversation loses every pane's state. Matches
  // the persistent-workspace pattern where every saved view
  // has a backing workspace row.
  const autoCreateAttemptedRef = useRef(false);
  useEffect(() => {
    if (workspaceId) return;
    if (!projectId) return;
    if (autoCreateAttemptedRef.current) return;
    autoCreateAttemptedRef.current = true;
    // No cancelled flag: React 18 StrictMode fires cleanup between the
    // double-invoke passes, and the autoCreateAttemptedRef sentinel
    // already prevents a second POST. Using a closure-local cancelled
    // flag would silently drop the single POST's setWorkspaceId —
    // leaving the component forever without a workspace_id, which is
    // what broke the snapshot stack. React 18 tolerates setState on
    // an unmounted tree, and the real unmount/remount path is rare.
    void (async () => {
      try {
        const initialSettings = serialiseWorkspaceSettings({
          workspace_id: null,
          graphs,
          pane_states: [],
          situation,
          situation_dismissed: situationDismissed,
        });
        const created = await apiFetch<NetworkWorkspaceRow>(
          "/network/workspaces",
          {
            method: "POST",
            body: JSON.stringify({
              project_id: projectId,
              name: defineSourceText("Network workspace {value0}", { value0: new Date().toLocaleString(getActiveLocale()) }),
              source_type: "entities",
              settings_json: initialSettings,
            }),
          },
        );
        setWorkspaceId(created.id);
        setWorkspaceName(created.name);
        lastPersistedSettingsKeyRef.current = stableStringify(initialSettings);
      } catch (err) {
        console.warn("Auto-create network workspace failed", err);
      }
    })();
  }, [workspaceId, projectId, graphs, situation, situationDismissed]);

  return {
    initialSnapshot,
    graphs,
    setGraphs,
    workspaceId,
    setWorkspaceId,
    workspaceName,
    setWorkspaceName,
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
    setActivePaneIndex,
  };
}

export type NetworkWorkspaceIdentity = ReturnType<
  typeof useNetworkWorkspaceIdentity
>;
