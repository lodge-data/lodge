/**
 * Transform workspace pane mounted in the research-agent chat.
 *
 * Renders the full TransformEditor (CodeMirror, Save / Checkpoint /
 * Run, realtime collab, tests tab) inline in the workspace pane,
 * with ``embedded`` set so the editor skips the page-level chrome
 * and the metadata sidebar (the pane is too narrow for that to be
 * useful). The standalone /projects/{p}/transforms/{id} page uses
 * the same component without ``embedded``.
 *
 * Conversations seeded with workspace_kind="transform" land here
 * with the transform_id in initialData. Without an id we show a
 * placeholder.
 *
 * Agent edits (control_transform_workspace replace_source / append_source)
 * arrive through ``commandRef`` with ``force_reload=true``. The
 * backend has already cleared the collab document's ydoc_state, so
 * we bump a remount key on the editor — the new mount creates a
 * fresh Yjs session whose onLoadDocument seeds from the new
 * materialized_text rather than replaying the previous CRDT log.
 */

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import {
  fetchTransform,
  type TransformSummary,
} from "@/modules/transforms/api";
import { TransformEditor } from "@/modules/transforms/TransformEditor";
import type { WorkspaceCommandHandler } from "../workspaceCommandTypes";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TransformWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
}

function transformIdFrom(data: Record<string, unknown> | null): string | null {
  const raw = data?.workspace_id ?? data?.workspaceId ?? data?.transform_id;
  return typeof raw === "string" && raw.length > 0 ? raw : null;
}

const RELOAD_ACTIONS = new Set(["replace_source", "append_source"]);

export function TransformWorkspace({
  initialData,
  commandRef,
}: TransformWorkspaceProps) {
  const { t: i18nT } = useI18n();
  const initialId = transformIdFrom(initialData);
  // Two pieces of state drive the editor:
  // - transformId: which transform to load (changes when the agent
  //   says 'open' a different one)
  // - reloadKey: bump-on-reload counter used as React key on the
  //   editor, so an agent replace_source forces a remount
  const [transformId, setTransformId] = useState<string | null>(initialId);
  const [reloadKey, setReloadKey] = useState(0);
  const [transform, setTransform] = useState<TransformSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Keep transformId in sync with initialData when the parent
  // re-mounts us with a different workspace id (chat history nav,
  // 'open another transform' from the agent).
  useEffect(() => {
    const next = transformIdFrom(initialData);
    if (next && next !== transformId) {
      queueMicrotask(() => {
        setTransformId(next);
        setTransform(null);
        setError(null);
      });
    }
  }, [initialData, transformId]);

  // Resolve project_id by fetching the transform once. The editor
  // needs (transformId, projectId); the chat seed only carries id.
  // The editor also fetches internally, so this is an extra call —
  // accepted for self-containment.
  useEffect(() => {
    if (!transformId) {
      queueMicrotask(() => {
        setTransform(null);
        setError(null);
      });
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    queueMicrotask(() => {
      if (!cancelled) {
        setTransform(null);
        setError(null);
      }
    });
    fetchTransform(transformId, controller.signal)
      .then((row) => {
        if (!cancelled) setTransform(row);
      })
      .catch((err) => {
        if (cancelled || err?.name === "AbortError") return;
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load transform"),
        );
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [transformId, reloadKey]);

  // Agent command handler. Two cases we care about:
  // - { workspace_id: <new>, action: 'open' } → switch to the new id
  // - { force_reload: true } → bump remount key, force fresh Yjs session
  // Anything else is a no-op at this layer (the underlying editor
  // doesn't accept commands directly today).
  const handleCommand = useCallback(
    (command: Record<string, unknown>) => {
      const next = transformIdFrom(command);
      if (next && next !== transformId) {
        setTransformId(next);
      }
      const action = command.action;
      const forceReload = command.force_reload === true;
      if (
        forceReload ||
        (typeof action === "string" && RELOAD_ACTIONS.has(action))
      ) {
        setReloadKey((k) => k + 1);
      }
    },
    [transformId],
  );

  const handleCommandRef = useRef(handleCommand);

  useEffect(() => {
    handleCommandRef.current = handleCommand;
  }, [handleCommand]);

  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = (command: Record<string, unknown>) =>
      handleCommandRef.current(command);
    return () => {
      commandRef.current = null;
    };
  }, [commandRef]);

  if (!transformId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Open a transform to see it here.")}
      </div>
    );
  }

  if (error) {
    return (
      <div className="m-4 rounded border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive">
        {error}
      </div>
    );
  }

  if (transform === null) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Loading transform…")}
      </div>
    );
  }

  return (
    <TransformEditor
      key={`${transform.id}:${reloadKey}`}
      transformId={transform.id}
      projectId={transform.project_id}
      embedded
    />
  );
}
