import { IconDownload, IconLoader2 } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { defineSourceText, localizeText, useI18n } from "@/lib/i18n";
import {
  DATA_EXPORT_ANCHOR,
  POLL_MS,
  exportPercent,
  exportStatusLabel,
  isActiveExport,
  type DataExport,
  type DataExportLink,
  type DataExportList,
  type DataExportStarted,
} from "./dataExport";

/** Start, follow, cancel and download the organization's export of its data. */
export function OrganizationDataExport() {
  const { t: i18nT, formatDateTime, formatBytes } = useI18n();
  const [exports, setExports] = useState<DataExport[]>([]);
  const [retentionDays, setRetentionDays] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>("load");
  const [error, setError] = useState<string | null>(null);
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    const req = ++reqRef.current;
    try {
      const list = await apiFetch<DataExportList>("/admin/data-exports");
      if (req !== reqRef.current) return;
      setExports(list.exports);
      setRetentionDays(list.retention_days);
    } catch (e: unknown) {
      if (req !== reqRef.current) return;
      setError(
        extractErrorMessage(e, defineSourceText("Failed to load data exports")),
      );
    } finally {
      if (req === reqRef.current)
        setBusy((value) => (value === "load" ? null : value));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // The export-ready email links to this section. It mounts after the page
  // loads, so the browser's own jump to the anchor has already passed.
  const loaded = busy !== "load";
  useEffect(() => {
    if (!loaded || window.location.hash !== `#${DATA_EXPORT_ANCHOR}`) return;
    document
      .getElementById(DATA_EXPORT_ANCHOR)
      ?.scrollIntoView({ block: "start" });
  }, [loaded]);

  const active = exports.find(isActiveExport) ?? null;
  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(() => void load(), POLL_MS);
    return () => clearTimeout(timer);
  }, [active, load]);

  const runAction = async (
    key: string,
    fallback: string,
    action: () => Promise<void>,
  ) => {
    setBusy(key);
    setError(null);
    try {
      await action();
    } catch (e: unknown) {
      setError(extractErrorMessage(e, fallback));
    } finally {
      setBusy(null);
    }
  };

  const start = () =>
    runAction(
      "start",
      defineSourceText("Failed to start the export"),
      async () => {
        await apiFetch<DataExportStarted>("/admin/data-exports", {
          method: "POST",
        });
        await load();
      },
    );

  const cancel = (run: DataExport) =>
    runAction(
      `cancel:${run.id}`,
      defineSourceText("Failed to cancel the export"),
      async () => {
        await apiFetch<DataExport>(`/admin/data-exports/${run.id}/cancel`, {
          method: "POST",
        });
        await load();
      },
    );

  const download = (run: DataExport) =>
    runAction(
      `download:${run.id}`,
      defineSourceText("Failed to start the download"),
      async () => {
        const link = await apiFetch<DataExportLink>(
          `/admin/data-exports/${run.id}/download-link`,
          { method: "POST" },
        );
        window.location.assign(link.url);
      },
    );

  const percent = active ? exportPercent(active) : null;

  return (
    <section
      id={DATA_EXPORT_ANCHOR}
      tabIndex={-1}
      className="scroll-mt-4 space-y-3 focus:outline-none"
    >
      <div className="space-y-1">
        <h2 className="text-sm font-semibold">{i18nT("Export your data")}</h2>
        <p className="text-sm text-muted-foreground">
          {retentionDays === null
            ? i18nT(
                "Download everything your organization stores in Lodge: every record, every original file and a manifest. Passwords, keys and other credentials are never included.",
              )
            : i18nT(
                "Download everything your organization stores in Lodge: every record, every original file and a manifest. Passwords, keys and other credentials are never included. An export can be downloaded for {value0} days, or until a newer export finishes.",
                { value0: retentionDays },
              )}
        </p>
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {active ? (
        <div className="space-y-2 rounded border border-border p-3">
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0 text-sm">
              <span className="font-medium">
                {localizeText(exportStatusLabel(active))}
              </span>
              {active.stage && active.status !== "queued" && (
                <span className="ml-2 truncate text-muted-foreground">
                  {active.stage}
                </span>
              )}
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => cancel(active)}
              disabled={busy !== null || active.cancel_requested_at !== null}
            >
              {active.cancel_requested_at
                ? i18nT("Cancelling")
                : i18nT("Cancel export")}
            </Button>
          </div>
          <div
            role="progressbar"
            aria-label={i18nT("Export progress")}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent ?? undefined}
            className="h-1.5 w-full overflow-hidden rounded bg-muted"
          >
            <div
              className={`h-full bg-primary transition-[width] ${percent === null ? "w-1/12 animate-pulse" : ""}`}
              style={percent === null ? undefined : { width: `${percent}%` }}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            {active.status === "stalled"
              ? i18nT(
                  "This export has stopped reporting progress. Lodge restarts it automatically.",
                )
              : i18nT(
                  "You can leave this page. Lodge emails you when the export is ready.",
                )}
          </p>
        </div>
      ) : (
        <Button size="sm" onClick={start} disabled={busy !== null}>
          {busy === "start" ? (
            <IconLoader2 size={14} className="animate-spin" />
          ) : (
            i18nT("Start export")
          )}
        </Button>
      )}

      {busy === "load" && exports.length === 0 ? (
        <p className="text-sm text-muted-foreground">{i18nT("Loading")}</p>
      ) : exports.length === 0 ? (
        <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
          {i18nT("No exports yet.")}
        </p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
              <th className="px-2 py-1">{i18nT("Requested")}</th>
              <th className="px-2 py-1">{i18nT("Status")}</th>
              <th className="px-2 py-1">{i18nT("Contents")}</th>
              <th className="px-2 py-1">{i18nT("Available until")}</th>
              <th className="px-2 py-1">
                <span className="sr-only">{i18nT("Download")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {exports.map((run) => (
              <tr key={run.id} className="border-t align-top">
                <td className="px-2 py-1 whitespace-nowrap">
                  {formatDateTime(run.created_at)}
                </td>
                <td className="px-2 py-1">
                  <div
                    className={
                      run.status === "failed"
                        ? "text-destructive"
                        : "text-muted-foreground"
                    }
                  >
                    {localizeText(exportStatusLabel(run))}
                  </div>
                  {run.status === "failed" && run.error && (
                    <div className="text-xs text-destructive">{run.error}</div>
                  )}
                </td>
                <td className="px-2 py-1 text-xs text-muted-foreground">
                  {run.status === "completed" ? (
                    <>
                      <div>
                        {i18nT(
                          "{tables, plural, one {# table} other {# tables}}, {rows, plural, one {# row} other {# rows}}, {files, plural, one {# file} other {# files}}",
                          {
                            tables: run.table_count,
                            rows: run.row_count,
                            files: run.file_count,
                          },
                        )}
                        {run.archive_bytes !== null &&
                          ` (${formatBytes(run.archive_bytes)})`}
                      </div>
                      {run.unreadable_count > 0 && (
                        <div>
                          {i18nT(
                            "{count, plural, one {# stored item could not be read.} other {# stored items could not be read.}} The archive lists each one in unreadable.jsonl.",
                            { count: run.unreadable_count },
                          )}
                        </div>
                      )}
                      {run.notification === "unavailable" &&
                        run.downloadable && (
                          <div>
                            {i18nT(
                              "No email was sent because email is not set up for this organization.",
                            )}
                          </div>
                        )}
                    </>
                  ) : (
                    "-"
                  )}
                </td>
                <td className="px-2 py-1 whitespace-nowrap text-xs text-muted-foreground">
                  {run.status === "completed" && run.expires_at
                    ? formatDateTime(run.expires_at)
                    : "-"}
                </td>
                <td className="px-2 py-1 text-right">
                  {run.downloadable && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => download(run)}
                      disabled={busy !== null}
                    >
                      {busy === `download:${run.id}` ? (
                        <IconLoader2 size={14} className="animate-spin" />
                      ) : (
                        <IconDownload size={14} />
                      )}
                      {i18nT("Download")}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
