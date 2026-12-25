import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { TenantOption } from "@/hooks/useAdminTenants";
import { formatNumber, useI18n } from "@/lib/i18n";

/** The durable run behind a move, as the admin API reports it. */
export interface TenantMoveRun {
  id: string;
  project_id: string;
  project_name: string;
  target_tenant_id: string;
  status: string;
  stage: string;
  error: string | null;
  blocked_reason: string | null;
  cancel_requested_at: string | null;
  work_units_done: number;
  work_units_total: number | null;
}

const ACTIVE_STATUSES = ["queued", "running", "stalled"];

function isTenantMoveActive(status: string): boolean {
  return ACTIVE_STATUSES.includes(status);
}

export interface MoveProjectTarget {
  id: string;
  name: string;
  tenant_id: string | null;
}

/** Move a project, and all of its data, to another tenant.
 *
 * The move itself re-stamps every project-scoped and entity-child table in the
 * schema, so it runs in a worker and can take minutes. This dialog owns the
 * whole run: it queues one, follows the table it has reached, and can stop it.
 * Reopening the dialog re-attaches to a move already in flight rather than
 * queueing a second one.
 */
export function MoveProjectToTenantDialog({
  project,
  tenants,
  tenantsError,
  onClose,
  onMoved,
}: {
  project: MoveProjectTarget | null;
  tenants: TenantOption[];
  tenantsError: string | null;
  onClose: () => void;
  onMoved: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [targetTenantId, setTargetTenantId] = useState("");
  const [run, setRun] = useState<TenantMoveRun | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const projectId = project?.id ?? null;
  const active = run !== null && isTenantMoveActive(run.status);

  const refresh = useCallback(async (): Promise<void> => {
    if (!projectId) return;
    try {
      setRun(
        await apiFetch<TenantMoveRun | null>(
          `/admin/projects/${projectId}/tenant-move`,
        ),
      );
    } catch {
      // A failed status read is not a failed move: leave the last known state
      // on screen rather than blanking the progress an operator is watching.
    }
  }, [projectId]);

  // Re-attach on open: a move survives the dialog, the page and the browser.
  useEffect(() => {
    if (!projectId) {
      setRun(null);
      setTargetTenantId("");
      return;
    }
    void refresh();
  }, [projectId, refresh]);

  // Follow a live move, and only a live move: the loop stops at a terminal
  // status, so a finished move costs nothing.
  //
  // Self-scheduling rather than setInterval, because the status read competes
  // with the move's own sequential scans for the database: an interval that
  // fires while the previous read is still outstanding stacks requests and
  // lets an out-of-order response walk the progress bar backwards. The delay
  // then grows, because what it is watching is a table boundary that on the
  // big tables is minutes apart, and a move may legitimately run for hours.
  useEffect(() => {
    if (!projectId || !active) return;
    let disposed = false;
    let timer = 0;
    const startedAt = Date.now();

    const delay = () => {
      const elapsed = Date.now() - startedAt;
      if (elapsed < 30_000) return 2_000;
      if (elapsed < 300_000) return 5_000;
      return 15_000;
    };

    const tick = async () => {
      // A backgrounded tab watches nothing; it re-reads on the way back.
      if (!document.hidden) await refresh();
      if (disposed) return;
      timer = window.setTimeout(() => void tick(), delay());
    };

    const onVisible = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    timer = window.setTimeout(() => void tick(), 2_000);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [projectId, active, refresh]);

  // The list behind the dialog is stale the moment a move lands.
  const [settled, setSettled] = useState<string | null>(null);
  useEffect(() => {
    if (run === null || isTenantMoveActive(run.status)) return;
    if (settled === run.id) return;
    setSettled(run.id);
    if (run.status === "completed") {
      toast.success(
        i18nT('Moved "{value0}" to its new tenant', { value0: run.project_name }),
      );
      onMoved();
    } else if (run.status === "failed") {
      toast.error(run.error ?? i18nT("Move failed"));
    }
  }, [run, settled, i18nT, onMoved]);

  const startMove = async () => {
    if (!project || !targetTenantId) return;
    setSubmitting(true);
    try {
      const queued = await apiFetch<TenantMoveRun>(
        `/admin/projects/${project.id}/tenant`,
        { method: "PUT", body: JSON.stringify({ tenant_id: targetTenantId }) },
      );
      setSettled(null);
      setRun(queued);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Move failed"));
    } finally {
      setSubmitting(false);
    }
  };

  const cancelMove = async () => {
    if (!project) return;
    try {
      const cancelled = await apiFetch<TenantMoveRun>(
        `/admin/projects/${project.id}/tenant-move/cancel`,
        { method: "POST" },
      );
      setRun(cancelled);
      toast.success(i18nT("Stopping the move. Nothing moves until it finishes."));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Cancel failed"));
    }
  };

  const tablesDone = run?.work_units_done ?? 0;
  const tablesTotal = run?.work_units_total ?? 0;
  const percent =
    tablesTotal > 0 ? Math.min(100, Math.round((tablesDone / tablesTotal) * 100)) : 0;

  return (
    <Dialog
      open={project !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{i18nT("Move project to tenant")}</DialogTitle>
          <DialogDescription>
            {i18nRich(
              "Move “{value0}” and all of its data (entities, relationships, operations, files) to another tenant. The project's owner keeps their role in the new tenant.",
              { value0: project?.name },
            )}
          </DialogDescription>
        </DialogHeader>

        {active ? (
          <div className="space-y-2">
            <div className="h-1.5 w-full overflow-hidden rounded bg-muted">
              <div
                className="h-full bg-primary transition-[width] duration-500"
                style={{ width: `${percent}%` }}
              />
            </div>
            <p className="text-sm text-muted-foreground">
              {run?.status === "queued"
                ? (run?.blocked_reason ?? i18nT("Waiting to start…"))
                : i18nT("Re-stamping {value0} of {value1} tables", {
                    value0: formatNumber(tablesDone),
                    value1: formatNumber(tablesTotal),
                  })}
            </p>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "This can take a while. It is safe to close this window; the move keeps running and nothing changes until it finishes.",
              )}
            </p>
          </div>
        ) : (
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="move-tenant-select">
              {i18nT("Target tenant")}
            </label>
            <select
              id="move-tenant-select"
              className="h-9 w-full rounded border border-border bg-background px-2 text-sm"
              value={targetTenantId}
              onChange={(event) => setTargetTenantId(event.target.value)}
            >
              <option value="">{i18nT("Select a tenant…")}</option>
              {tenants
                .filter((tenant) => tenant.id !== project?.tenant_id)
                .map((tenant) => (
                  <option key={tenant.id} value={tenant.id}>
                    {tenant.name}
                  </option>
                ))}
            </select>
            {tenantsError ? (
              <p className="text-sm text-destructive">{tenantsError}</p>
            ) : null}
            {run?.status === "failed" && run.error ? (
              <p className="text-sm text-destructive">{run.error}</p>
            ) : null}
          </div>
        )}

        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose}>
            {active ? i18nT("Close") : i18nT("Cancel")}
          </Button>
          {active ? (
            <Button
              type="button"
              variant="destructive"
              onClick={cancelMove}
              disabled={run?.cancel_requested_at != null}
            >
              {i18nT("Stop move")}
            </Button>
          ) : (
            <Button
              type="button"
              onClick={startMove}
              disabled={!targetTenantId || submitting}
            >
              {submitting ? i18nT("Starting…") : i18nT("Move")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
