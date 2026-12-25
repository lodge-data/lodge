import {
  IconDatabaseExport,
  IconDownload,
  IconLoader2,
  IconPlus,
  IconRefresh,
  IconRestore,
  IconTrash,
  IconUpload,
} from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";

import { AssetRestoreDialog } from "./backups/AssetRestoreDialog";
import { ScheduleSection } from "./backups/BackupScheduleSection";
import { formatDate, formatElapsed } from "./backups/helpers";
import type { BackupResponse, BackupRunResponse } from "./backups/types";

export function AdminBackups() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const { user } = useAuth();
  const { formatBytes } = useI18n();
  const [backups, setBackups] = useState<BackupResponse[]>([]);
  const [currentRun, setCurrentRun] = useState<BackupRunResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createStartedAt, setCreateStartedAt] = useState<number | null>(null);
  const [createElapsedSeconds, setCreateElapsedSeconds] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [restoreFile, setRestoreFile] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastRunStatusRef = useRef<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<BackupResponse[]>("/admin/backups");
      setBackups(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load backups"));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadCurrentRun = useCallback(async () => {
    try {
      const run = await apiFetch<BackupRunResponse | null>(
        "/admin/backups/runs/current",
      );
      setCurrentRun(run);
      const previous = lastRunStatusRef.current;
      if (run?.status && previous === "running" && run.status !== "running") {
        if (run.status === "success" && run.filename) {
          toast.success(
            i18nT("Created snapshot backup {value0}", { value0: run.filename }),
          );
          void load();
        } else if (run.status === "failure") {
          setError(run.error_text ?? defineSourceText("Backup failed"));
        }
      }
      lastRunStatusRef.current = run?.status ?? null;
    } catch {
      // Non-fatal: the backup list still loads, and create errors surface separately.
    }
  }, [i18nT, load]);

  useEffect(() => {
    load();
    loadCurrentRun();
  }, [load, loadCurrentRun]);

  const runningRun = currentRun?.status === "running";
  const visibleBackupRunning = creating || runningRun;
  const runningStartedAt =
    runningRun && currentRun
      ? Date.parse(currentRun.started_at)
      : createStartedAt;

  useEffect(() => {
    if (
      !visibleBackupRunning ||
      runningStartedAt === null ||
      Number.isNaN(runningStartedAt)
    ) {
      setCreateElapsedSeconds(0);
      return;
    }
    const updateElapsed = () => {
      setCreateElapsedSeconds(
        Math.max(0, Math.floor((Date.now() - runningStartedAt) / 1000)),
      );
    };
    updateElapsed();
    const timer = window.setInterval(updateElapsed, 1000);
    return () => window.clearInterval(timer);
  }, [runningStartedAt, visibleBackupRunning]);

  useEffect(() => {
    if (!runningRun) return;
    const timer = window.setInterval(() => {
      void loadCurrentRun();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [loadCurrentRun, runningRun]);

  const createBackup = async () => {
    if (
      !(await confirm({
        title: i18nT("Create a new snapshot backup?"),
        description: i18nT(
          "This creates a pg_dump snapshot for manual export, asset restore, and migration rehearsal. Production point-in-time recovery is managed on the Disaster recovery page.",
        ),
        confirmLabel: i18nT("Create backup"),
        variant: "default",
      }))
    ) {
      return;
    }
    setCreating(true);
    setCreateStartedAt(Date.now());
    setError(null);
    try {
      const run = await apiFetch<BackupRunResponse>("/admin/backups", {
        method: "POST",
      });
      setCurrentRun(run);
      lastRunStatusRef.current = run.status;
      toast.success(i18nT("Snapshot backup started"));
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Backup failed"));
      await loadCurrentRun();
    } finally {
      setCreating(false);
      setCreateStartedAt(null);
    }
  };

  const downloadBackup = (filename: string) => {
    window.location.href = `/api/admin/backups/${encodeURIComponent(filename)}/download`;
  };

  const deleteBackup = async (filename: string) => {
    if (
      !(await confirm({
        title: defineText('Delete backup "{value0}"?', { value0: filename }),
        description: i18nT(
          "This permanently removes the file from the backup volume and cannot be undone.",
        ),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/backups/${encodeURIComponent(filename)}`, {
        method: "DELETE",
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Delete failed"));
    }
  };

  const handleUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!file.name.endsWith(".dump")) {
      setError(defineSourceText("Upload filename must end with .dump"));
      event.target.value = "";
      return;
    }
    setUploading(true);
    setError(null);
    try {
      const formData = new FormData();
      formData.append("file", file, file.name);
      const res = await fetch("/api/admin/backups/upload", {
        method: "POST",
        credentials: "include",
        body: formData,
      });
      if (!res.ok) {
        const text = await res.text();
        throw new Error(
          text ||
            defineSourceText("Upload failed ({status})", {
              status: res.status,
            }),
        );
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : i18nT("Upload failed"));
    } finally {
      setUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  return (
    <div className="flex h-full flex-col">
      {restoreFile && (
        <AssetRestoreDialog
          filename={restoreFile}
          onClose={() => setRestoreFile(null)}
        />
      )}

      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconDatabaseExport className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Backups")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".dump"
            className="hidden"
            onChange={handleUpload}
          />
          <Button
            size="sm"
            variant="outline"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
          >
            <IconUpload className="mr-1 h-3.5 w-3.5" />
            {uploading ? i18nT("Uploading...") : i18nT("Upload")}
          </Button>
          <Button
            size="sm"
            onClick={createBackup}
            disabled={visibleBackupRunning}
          >
            {visibleBackupRunning ? (
              <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlus className="mr-1 h-3.5 w-3.5" />
            )}
            {visibleBackupRunning
              ? i18nT("Creating snapshot")
              : i18nT("Create backup")}
          </Button>
          <button
            onClick={load}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nT("Refresh")}
          </button>
        </div>
      </div>
      <Separator />

      <ScheduleSection tenantId={user?.tenant_id} />

      {visibleBackupRunning && (
        <div className="m-3 rounded border border-blue-400/40 bg-blue-500/5 px-3 py-2 text-xs text-foreground">
          <div className="flex items-start gap-2">
            <IconLoader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-blue-600" />
            <div className="min-w-0">
              <div className="font-medium">
                {i18nT("Snapshot backup is running")}
              </div>
              <p className="mt-0.5 text-muted-foreground">
                {i18nT(
                  "Lodge is exporting the database with pg_dump and storing the dump in the configured backup store. This can take a few minutes for local development databases with large blobs.",
                )}
              </p>
              <div className="mt-1 font-mono text-caption text-muted-foreground">
                {i18nT("Elapsed: {value0} {value1} {value2}", {
                  value0: formatElapsed(createElapsedSeconds),
                  value1: " ",
                  value2: currentRun?.id
                    ? i18nT(" · Run {id}", {
                        id: currentRun.id.slice(0, 8),
                      })
                    : "",
                })}
              </div>
            </div>
          </div>
        </div>
      )}

      {currentRun?.status === "failure" && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {i18nRich("Last snapshot backup failed: {value0}", {
            value0: currentRun.error_text ?? i18nT("Unknown error"),
          })}
        </div>
      )}

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="border-b border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
        {i18nT(
          "Snapshot backups are pg_dump files for manual export, migration rehearsal, and row-level asset restore. Production recovery uses {value0}",
          { value0: " " },
        )}
        <a
          href="/admin/dr"
          className="font-medium text-foreground underline-offset-2 hover:underline"
        >
          {i18nT("Disaster recovery")}
        </a>
        {i18nT(
          "{value0} with WAL-G/PITR; stopped-container full restore stays in {value1}",
          { value0: " ", value1: " " },
        )}
        <code>docs/operations/operating.md</code>{" "}
        {i18nT("and {value0}", { value0: " " })}
        <code>scripts/dr/restore.sh</code>.
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {backups.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {loading
              ? i18nT("Loading...")
              : i18nT(
                  'No snapshot backups yet. Click "Create backup" above, or run ./scripts/dr/backup.sh on the host.',
                )}
          </div>
        ) : (
          <div className="overflow-hidden rounded border border-border">
            <table className="w-full text-xs">
              <thead className="bg-muted/30">
                <tr>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Filename")}
                  </th>
                  <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                    {i18nT("Size")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Created")}
                  </th>
                  <th className="w-28 px-3 py-2"></th>
                </tr>
              </thead>
              <tbody>
                {backups.map((b) => (
                  <tr
                    key={b.filename}
                    className="border-t border-border hover:bg-surface-hover"
                  >
                    <td className="px-3 py-2 font-mono text-foreground">
                      {b.filename}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-foreground">
                      {formatBytes(b.size_bytes)}
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">
                      {formatDate(b.created_at)}
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex justify-end gap-1">
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          onClick={() => setRestoreFile(b.filename)}
                          title={i18nT("Restore asset from this backup")}
                          aria-label={i18nT("Restore asset from this backup")}
                        >
                          <IconRestore size={12} />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          onClick={() => downloadBackup(b.filename)}
                          title={i18nT("Download backup")}
                          aria-label={i18nT("Download backup")}
                        >
                          <IconDownload size={12} />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          onClick={() => deleteBackup(b.filename)}
                          title={i18nT("Delete backup")}
                          aria-label={i18nT("Delete backup")}
                          className="hover:text-destructive"
                        >
                          <IconTrash size={12} />
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
