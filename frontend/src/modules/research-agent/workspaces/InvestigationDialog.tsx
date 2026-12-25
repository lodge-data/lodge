import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  createWorkspaceSnapshot,
  listWorkspaceSnapshots,
  type WorkspaceSnapshotRow,
} from "@/modules/snapshots/api";
import type { NetworkSituation } from "./NetworkWorkspace-snapshot";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface CommentRow {
  id: string;
  author_id: string;
  body: string;
  created_at: string;
}

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  workspaceName: string;
  captureSnapshot: () => Record<string, unknown>;
  onRestoreSnapshot: (snapshot: Record<string, unknown>) => void;
  onWorkspaceRenamed: (name: string) => void;
  situation: NetworkSituation | null;
  onSituationChange: (situation: NetworkSituation | null) => void;
}

const WHEN = new Intl.DateTimeFormat(getActiveLocale(), {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

export function InvestigationDialog({
  open,
  onOpenChange,
  workspaceId,
  workspaceName,
  captureSnapshot,
  onRestoreSnapshot,
  onWorkspaceRenamed,
  situation,
  onSituationChange,
}: Props) {
  const { t: i18nT } = useI18n();
  const [snapshots, setSnapshots] = useState<WorkspaceSnapshotRow[]>([]);
  const [comments, setComments] = useState<CommentRow[]>([]);
  const [comment, setComment] = useState("");
  const [name, setName] = useState(workspaceName);
  const [busy, setBusy] = useState(false);
  const [situationDraft, setSituationDraft] = useState<NetworkSituation>(
    () =>
      situation ?? {
        title: workspaceName,
        question: "",
        summary: "",
        next_action: "",
        status: "active",
        severity: "routine",
      },
  );
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [nextSnapshots, nextComments] = await Promise.all([
        listWorkspaceSnapshots("network", workspaceId, 100),
        apiFetch<CommentRow[]>(
          `/assets/network_workspace/${workspaceId}/comments?limit=100`,
        ),
      ]);
      setSnapshots(nextSnapshots);
      setComments(nextComments);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Could not load investigation"),
      );
    }
  }, [workspaceId]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [open, refresh]);

  const saveName = async () => {
    const nextName = name.trim();
    if (!nextName || nextName === workspaceName) return;
    setBusy(true);
    try {
      await apiFetch(`/network/workspaces/${workspaceId}`, {
        method: "PATCH",
        body: JSON.stringify({ name: nextName }),
      });
      onWorkspaceRenamed(nextName);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Could not rename investigation"),
      );
    } finally {
      setBusy(false);
    }
  };

  const saveCheckpoint = async () => {
    setBusy(true);
    try {
      await createWorkspaceSnapshot({
        workspace_kind: "network",
        workspace_id: workspaceId,
        state: captureSnapshot(),
      });
      await refresh();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Could not save checkpoint"),
      );
    } finally {
      setBusy(false);
    }
  };

  const postComment = async () => {
    const body = comment.trim();
    if (!body) return;
    setBusy(true);
    try {
      await apiFetch(`/assets/network_workspace/${workspaceId}/comments`, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
      setComment("");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Could not post comment"));
    } finally {
      setBusy(false);
    }
  };

  const saveSituation = async () => {
    const title = situationDraft.title.trim();
    if (!title) return;
    setBusy(true);
    try {
      const next = { ...situationDraft, title };
      onSituationChange(next);
      await createWorkspaceSnapshot({
        workspace_kind: "network",
        workspace_id: workspaceId,
        state: { ...captureSnapshot(), situation: next },
      });
      await refresh();
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Could not save situation"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[80vh] gap-3 p-4 sm:max-w-2xl">
        <DialogHeader className="gap-0.5">
          <DialogTitle className="sr-only">
            {i18nT("Investigation")}
          </DialogTitle>
          <div className="flex min-w-0 gap-1.5 pr-8">
            <input
              aria-label={i18nT("Investigation name")}
              value={name}
              maxLength={256}
              onChange={(event) => setName(event.target.value)}
              className="h-7 min-w-0 flex-1 rounded border border-border bg-background px-2 text-sm font-semibold outline-none focus-visible:ring-1 focus-visible:ring-ring"
            />
            <Button
              size="xs"
              variant="outline"
              disabled={busy || !name.trim() || name.trim() === workspaceName}
              onClick={() => void saveName()}
            >
              {i18nT("Rename")}
            </Button>
          </div>
          <DialogDescription>
            {i18nT(
              "Restorable map checkpoints and the shared investigation log.",
            )}
          </DialogDescription>
        </DialogHeader>
        {error ? <p className="text-xs text-destructive">{error}</p> : null}
        <section className="grid gap-2 rounded border border-border p-2 sm:grid-cols-2">
          <input
            aria-label={i18nT("Situation title")}
            value={situationDraft.title}
            maxLength={512}
            onChange={(event) =>
              setSituationDraft((current) => ({
                ...current,
                title: event.target.value,
              }))
            }
            className="h-7 min-w-0 rounded border border-border bg-background px-2 text-xs font-semibold"
            placeholder={i18nT("Situation title")}
          />
          <div className="flex gap-1">
            <select
              aria-label={i18nT("Situation status")}
              value={situationDraft.status}
              onChange={(event) =>
                setSituationDraft((current) => ({
                  ...current,
                  status: event.target.value as NetworkSituation["status"],
                }))
              }
              className="h-7 min-w-0 flex-1 rounded border border-border bg-background px-1 text-xs"
            >
              <option value="active">{i18nT("Active")}</option>
              <option value="monitoring">{i18nT("Monitoring")}</option>
              <option value="resolved">{i18nT("Resolved")}</option>
            </select>
            <select
              aria-label={i18nT("Situation severity")}
              value={situationDraft.severity}
              onChange={(event) =>
                setSituationDraft((current) => ({
                  ...current,
                  severity: event.target.value as NetworkSituation["severity"],
                }))
              }
              className="h-7 min-w-0 flex-1 rounded border border-border bg-background px-1 text-xs"
            >
              <option value="routine">{i18nT("Routine")}</option>
              <option value="elevated">{i18nT("Elevated")}</option>
              <option value="critical">{i18nT("Critical")}</option>
            </select>
          </div>
          {[
            [i18nT("question"), i18nT("Decision question")],
            [i18nT("summary"), i18nT("Current assessment")],
            [i18nT("next_action"), i18nT("Next action")],
          ].map(([key, placeholder]) => (
            <textarea
              key={key}
              aria-label={placeholder}
              value={
                situationDraft[key as "question" | "summary" | "next_action"]
              }
              onChange={(event) =>
                setSituationDraft((current) => ({
                  ...current,
                  [key]: event.target.value,
                }))
              }
              rows={key === "summary" ? 2 : 1}
              className={`resize-none rounded border border-border bg-background px-2 py-1 text-xs ${key === "summary" ? "sm:col-span-2" : ""}`}
              placeholder={placeholder}
            />
          ))}
          <div className="flex justify-end gap-1 sm:col-span-2">
            {situation ? (
              <Button
                size="xs"
                variant="ghost"
                onClick={() => onSituationChange(null)}
              >
                {i18nT("Clear")}
              </Button>
            ) : null}
            <Button
              size="xs"
              disabled={busy || !situationDraft.title.trim()}
              onClick={() => void saveSituation()}
            >
              {i18nT("Save situation")}
            </Button>
          </div>
        </section>
        <div className="grid min-h-0 gap-3 sm:grid-cols-2">
          <section className="min-w-0">
            <div className="mb-1.5 flex items-center justify-between">
              <h3 className="text-xs font-semibold">{i18nT("Checkpoints")}</h3>
              <Button
                size="xs"
                onClick={() => void saveCheckpoint()}
                disabled={busy}
              >
                {i18nT("Save current view")}
              </Button>
            </div>
            <div className="max-h-72 overflow-y-auto rounded border border-border">
              {snapshots.length ? (
                [...snapshots].reverse().map((snapshot) => (
                  <button
                    key={snapshot.id}
                    type="button"
                    className="flex w-full items-center justify-between gap-2 border-b border-border px-2 py-1.5 text-left text-xs last:border-0 hover:bg-surface-hover"
                    onClick={() => {
                      onRestoreSnapshot(snapshot.state);
                      onOpenChange(false);
                    }}
                  >
                    <span>{WHEN.format(new Date(snapshot.created_at))}</span>
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Restore")}
                    </span>
                  </button>
                ))
              ) : (
                <p className="px-2 py-6 text-center text-xs text-muted-foreground">
                  {i18nT("No saved checkpoints.")}
                </p>
              )}
            </div>
          </section>
          <section className="min-w-0">
            <h3 className="mb-1.5 text-xs font-semibold">
              {i18nT("Discussion")}
            </h3>
            <div className="max-h-56 overflow-y-auto rounded border border-border">
              {comments.length ? (
                comments.map((row) => (
                  <div
                    key={row.id}
                    className="border-b border-border px-2 py-1.5 last:border-0"
                  >
                    <p className="whitespace-pre-wrap break-words text-xs">
                      {row.body}
                    </p>
                    <p className="mt-1 text-caption text-muted-foreground">
                      {WHEN.format(new Date(row.created_at))}
                    </p>
                  </div>
                ))
              ) : (
                <p className="px-2 py-6 text-center text-xs text-muted-foreground">
                  {i18nT("No discussion yet.")}
                </p>
              )}
            </div>
            <textarea
              aria-label={i18nT("Add investigation comment")}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
              maxLength={16 * 1024}
              rows={3}
              className="mt-2 w-full resize-none rounded border border-border bg-background px-2 py-1.5 text-xs outline-none focus-visible:ring-1 focus-visible:ring-ring"
              placeholder={i18nT("Record a finding or @mention a collaborator")}
            />
            <div className="mt-1 flex justify-end">
              <Button
                size="xs"
                disabled={busy || !comment.trim()}
                onClick={() => void postComment()}
              >
                {i18nT("Comment")}
              </Button>
            </div>
          </section>
        </div>
      </DialogContent>
    </Dialog>
  );
}
