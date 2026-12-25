import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  IconEye,
  IconHistory,
  IconLoader2,
  IconRestore,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { VersionRowsPreviewDialog } from "./VersionRowsPreviewDialog";
import {
  cancelTableRestore,
  listTableRestoreRuns,
  listTableTransactions,
  restoreTableTransaction,
  type DataTableRestoreRunRead,
  type DataTableTransactionRead,
} from "./api";

const PAGE_SIZE = 100;
const ACTIVE = new Set(["queued", "running", "cancelling"]);

interface Props {
  tableId: string;
  onChanged?: () => void;
}

export function DataTableVersionsWorkbench({ tableId, onChanged }: Props) {
  const { t: i18nT } = useI18n();
  const [versions, setVersions] = useState<DataTableTransactionRead[]>([]);
  const [runs, setRuns] = useState<DataTableRestoreRunRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
  const [target, setTarget] = useState<DataTableTransactionRead | null>(null);
  const [previewVersion, setPreviewVersion] =
    useState<DataTableTransactionRead | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const activeRunId = useRef<string | null>(null);
  const pollErrorShown = useRef(false);

  const reportError = useCallback(
    (error: unknown) =>
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to load versions"),
      ),
    [i18nT],
  );

  const reload = useCallback(async () => {
    const [nextVersions, nextRuns] = await Promise.all([
      listTableTransactions(tableId, { limit: PAGE_SIZE }),
      listTableRestoreRuns(tableId),
    ]);
    const nextActive = nextRuns.find((run) => ACTIVE.has(run.status));
    const completed = activeRunId.current
      ? nextRuns.find(
          (run) => run.id === activeRunId.current && run.status === "succeeded",
        )
      : undefined;
    setVersions(nextVersions);
    setRuns(nextRuns);
    setHasMore(nextVersions.length === PAGE_SIZE);
    setLoading(false);
    pollErrorShown.current = false;
    activeRunId.current = nextActive?.id ?? null;
    if (completed) onChanged?.();
  }, [onChanged, tableId]);

  useEffect(() => {
    void reload().catch((error) => {
      setLoading(false);
      reportError(error);
    });
  }, [reload, reportError]);

  const activeRun = useMemo(
    () => runs.find((run) => ACTIVE.has(run.status)),
    [runs],
  );
  useEffect(() => {
    if (!activeRun) return;
    const timer = window.setInterval(() => {
      void reload().catch((error) => {
        if (pollErrorShown.current) return;
        pollErrorShown.current = true;
        reportError(error);
      });
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeRun, reload, reportError]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const more = await listTableTransactions(tableId, {
        limit: PAGE_SIZE,
        offset: versions.length,
      });
      setVersions((current) => [...current, ...more]);
      setHasMore(more.length === PAGE_SIZE);
    } catch (error) {
      reportError(error);
    } finally {
      setLoadingMore(false);
    }
  };

  const cancelRestore = async (runId: string) => {
    try {
      await cancelTableRestore(tableId, runId);
      await reload();
    } catch (error) {
      reportError(error);
    }
  };

  const restore = async () => {
    if (!target) return;
    setBusy(true);
    try {
      await restoreTableTransaction(tableId, target.id);
      setTarget(null);
      await reload();
      toast.success(i18nT("Restore queued"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Restore failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      className="rounded-md border"
      data-testid="datatable-versions-workbench"
    >
      <header className="flex min-h-10 items-center gap-2 border-b px-3">
        <IconHistory className="h-4 w-4" />
        <span className="text-sm font-medium">{i18nT("Versions")}</span>
        <span className="text-muted-foreground text-xs">
          {i18nT("Preview history or restore it as a new current version.")}
        </span>
      </header>
      {activeRun ? (
        <div className="flex items-center gap-2 border-b bg-muted/20 px-3 py-2 text-xs">
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          <span className="font-medium">{i18nT("Restoring table")}</span>
          <span className="text-muted-foreground">
            {activeRun.progress.phase ?? activeRun.status}
            {typeof activeRun.progress.percent === "number"
              ? ` · ${activeRun.progress.percent}%`
              : ""}
          </span>
          <Button
            size="xs"
            variant="ghost"
            className="ml-auto"
            disabled={activeRun.status === "cancelling"}
            onClick={() => void cancelRestore(activeRun.id)}
          >
            {i18nT("Cancel")}
          </Button>
        </div>
      ) : null}
      <div className="max-h-96 overflow-auto" onWheel={handoffWheelAtBoundary}>
        {loading ? (
          <div className="flex items-center gap-2 p-3 text-sm text-muted-foreground">
            <IconLoader2 className="h-4 w-4 animate-spin" />{" "}
            {i18nT("Loading versions…")}
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-background text-muted-foreground sticky top-0 text-xs">
              <tr>
                <th className="px-3 py-2 text-left">{i18nT("Version")}</th>
                <th className="px-3 py-2 text-right">{i18nT("Rows")}</th>
                <th className="px-3 py-2 text-left">{i18nT("Change")}</th>
                <th className="px-3 py-2 text-left">{i18nT("Created")}</th>
                <th className="px-3 py-2 text-right">{i18nT("Actions")}</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((version) => (
                <tr key={version.id} className="border-t">
                  <td className="max-w-64 px-3 py-2">
                    <div className="flex items-center gap-2">
                      <span className="truncate font-medium">
                        {version.message || version.id.slice(0, 8)}
                      </span>
                      {version.is_current ? (
                        <Badge variant="secondary">{i18nT("Current")}</Badge>
                      ) : null}
                    </div>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {version.effective_row_count === null
                      ? i18nT("Unknown")
                      : version.effective_row_count.toLocaleString(
                          getActiveLocale(),
                        )}
                  </td>
                  <td className="text-muted-foreground px-3 py-2">
                    {version.transaction_type} ·{" "}
                    {version.row_count === null
                      ? i18nT("Not counted")
                      : version.row_count.toLocaleString(getActiveLocale())}
                  </td>
                  <td className="text-muted-foreground px-3 py-2 whitespace-nowrap">
                    {new Intl.DateTimeFormat(getActiveLocale(), {
                      dateStyle: "medium",
                      timeStyle: "short",
                    }).format(new Date(version.committed_at))}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex justify-end gap-1">
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            aria-label={i18nT("Preview this version")}
                            onClick={() => setPreviewVersion(version)}
                          >
                            <IconEye className="h-3.5 w-3.5" />
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>
                          {i18nT("Preview this version")}
                        </TooltipContent>
                      </Tooltip>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            aria-label={i18nT("Restore this version")}
                            disabled={version.is_current || Boolean(activeRun)}
                            onClick={() => setTarget(version)}
                          >
                            <IconRestore className="h-3.5 w-3.5" />
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>
                          {i18nT("Restore this version")}
                        </TooltipContent>
                      </Tooltip>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {hasMore ? (
        <div className="border-t p-2 text-center">
          <Button
            size="sm"
            variant="ghost"
            disabled={loadingMore}
            onClick={() => void loadMore()}
          >
            {loadingMore ? (
              <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : null}
            {i18nT("Load older versions")}
          </Button>
        </div>
      ) : null}

      <Dialog
        open={target !== null}
        onOpenChange={(open) => !open && setTarget(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{i18nT("Restore this table version?")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Lodge will create a new current version from the complete historical table. Existing history is preserved, so this restore can be reversed.",
              )}
            </DialogDescription>
          </DialogHeader>
          {target ? (
            <div className="rounded-md border p-3 text-sm">
              <div className="font-medium">
                {target.message || target.id.slice(0, 8)}
              </div>
              <div className="text-muted-foreground mt-1">
                {target.effective_row_count === null
                  ? i18nT("Historical row total unavailable")
                  : `${target.effective_row_count.toLocaleString(getActiveLocale())} ${i18nT("rows")}`}
              </div>
            </div>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">{i18nT("Cancel")}</Button>
            </DialogClose>
            <Button onClick={() => void restore()} disabled={busy}>
              {busy ? (
                <IconLoader2 className="mr-1 h-4 w-4 animate-spin" />
              ) : null}
              {i18nT("Restore as new version")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <VersionRowsPreviewDialog
        tableId={tableId}
        version={previewVersion}
        onOpenChange={(open) => {
          if (!open) setPreviewVersion(null);
        }}
      />
    </section>
  );
}
