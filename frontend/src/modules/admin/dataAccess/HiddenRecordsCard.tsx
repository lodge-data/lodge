import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { IconLock } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { ErrorNote } from "@/components/ui/section";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { accessChangesPath } from "@/modules/viewAs/unapprovedChanges";
import { accessRequest, messageOf, type AccessContext } from "./api";
import {
  confirmOutcome,
  groupBySheet,
  hasWaitingSheets,
  SHEET_CONFIRMED_EVENT,
  type ConfirmResult,
  type WaitingSheet,
  type WaitingSheets,
} from "./hiddenRecords";
import {
  HiddenSheetRow,
  QuietSheets,
  type ConfirmProgress,
} from "./HiddenSheetRows";

const SETTLED_POLL_MS = 30_000;
const BUSY_POLL_MS = 5_000;

/**
 * Records hidden until someone confirms the sheet they came from, in plain
 * words, with the button to confirm it right there. Renders nothing when no
 * record is hidden or the person may not see access settings.
 */
export function HiddenRecordsCard({
  projectId,
  context: given,
  mode = "inline",
}: {
  projectId: string;
  context?: AccessContext;
  /** ``inline`` renders sheet confirmation controls (Access Control); ``link`` links there. */
  mode?: "inline" | "link";
}) {
  const { can } = useAdminCan();
  const visible = can("access.rules.read");
  const context = useMemo(
    () => given ?? { projectId, tenantId: null },
    [given, projectId],
  );
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  // Sheets this person just confirmed, until the list says so itself.
  const [sent, setSent] = useState<ReadonlySet<string>>(new Set());
  const [progress, setProgress] = useState<ConfirmProgress | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [working, setWorking] = useState(false);
  const fetchSheets = useCallback(
    () => accessRequest<WaitingSheets>(context, "/waiting-sheets"),
    [context],
  );
  const { data, error, reload } = usePolledFetch(
    visible ? `${context.projectId}:${context.tenantId ?? ""}` : null,
    fetchSheets,
    working ? BUSY_POLL_MS : SETTLED_POLL_MS,
  );
  useEffect(() => {
    // Poll quickly only while a confirmation is still working through.
    setWorking(
      (data?.sheets ?? []).some(
        (sheet) => sheet.state !== "needs_confirmation",
      ),
    );
  }, [data]);

  const confirmOne = useCallback(
    async (sheet: WaitingSheet) => {
      setBusy((current) => new Set(current).add(sheet.key));
      setNotes((current) => ({ ...current, [sheet.key]: "" }));
      try {
        const result = await accessRequest<ConfirmResult>(
          context,
          `/waiting-sheets/${encodeURIComponent(sheet.key)}/confirm`,
          "POST",
        );
        setNotes((current) => ({
          ...current,
          [sheet.key]: confirmOutcome(result),
        }));
        if (result.not_allowed.length === 0 && result.failed.length === 0)
          setSent((current) => new Set(current).add(sheet.key));
        if (result.confirmed > 0)
          window.dispatchEvent(new Event(SHEET_CONFIRMED_EVENT));
      } catch (cause) {
        setNotes((current) => ({ ...current, [sheet.key]: messageOf(cause) }));
      } finally {
        setBusy((current) => {
          const next = new Set(current);
          next.delete(sheet.key);
          return next;
        });
      }
    },
    [context],
  );
  /** One at a time, so each sheet keeps its own answer and one refusal stops no other. */
  const confirm = useCallback(
    async (sheets: WaitingSheet[], counted = false) => {
      try {
        for (const [index, sheet] of sheets.entries()) {
          if (counted) setProgress({ done: index, total: sheets.length });
          await confirmOne(sheet);
        }
      } finally {
        if (counted) setProgress(null);
        reload();
      }
    },
    [confirmOne, reload],
  );

  if (!visible || !data || (!hasWaitingSheets(data) && !error)) return null;
  const heading =
    data.hidden === 0
      ? i18nT("Some sheets need a one-time OK")
      : data.hidden === 1
        ? i18nT("1 record is hidden right now")
        : i18nT("{count} records are hidden right now", {
            count: data.hidden,
          });

  if (mode === "link") {
    if (!hasWaitingSheets(data)) return null;
    return (
      <section
        aria-label={i18nT("Hidden records")}
        data-testid="hidden-records-card"
        data-mode="link"
        className="grid gap-3 rounded-lg border border-amber-300/60 bg-amber-50/60 p-4 dark:border-amber-500/30 dark:bg-amber-950/20"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 gap-3">
            <IconLock
              size={18}
              aria-hidden
              className="mt-0.5 shrink-0 text-amber-700 dark:text-amber-400"
            />
            <div className="grid min-w-0 gap-1">
              <h2 className="text-sm font-semibold">{heading}</h2>
              <p className="text-xs text-muted-foreground">
                {data.hidden === 0
                  ? i18nT("Nothing is hidden. Their next updates wait until then.")
                  : i18nT(
                      "They are new or changed. Check they look right, then show them.",
                    )}
              </p>
            </div>
          </div>
          <Button asChild size="sm">
            <Link to={accessChangesPath(projectId)}>
              {i18nT("Review in Access")}
            </Link>
          </Button>
        </div>
      </section>
    );
  }

  const shown = data.sheets.map((sheet) =>
    // Its answer is in; the next read says so too.
    sent.has(sheet.key) && sheet.state === "needs_confirmation"
      ? { ...sheet, state: "confirming" as const }
      : sheet,
  );
  const hiding = groupBySheet(shown.filter((sheet) => sheet.records > 0));
  const quiet = shown.filter((sheet) => sheet.records === 0);

  return (
    <section
      aria-label={i18nT("Hidden records")}
      data-testid="hidden-records-card"
      data-mode="inline"
      className="flex min-w-0 flex-col gap-2"
    >
      {error ? <ErrorNote>{error}</ErrorNote> : null}

      {hiding.length > 0 ? (
        <>
          <div className="flex min-w-0 flex-col gap-0.5">
            <h3 className="text-body font-medium text-foreground">
              {i18nT("Hidden until someone checks them")}
            </h3>
            <p className="text-label text-muted-foreground">
              {i18nT(
                "They are new or changed, and who can see them depends on what the sheet says. If they look right, show them.",
              )}
            </p>
          </div>
          <ul className="m-0 list-none divide-y divide-border/70 rounded-lg border border-border bg-card p-0">
            {hiding.map(({ sheet, members }) => (
              <HiddenSheetRow
                key={sheet.key}
                sheet={sheet}
                busy={members.some((item) => busy.has(item.key))}
                note={members
                  .map((item) => notes[item.key])
                  .filter(Boolean)
                  .join(" ")}
                onConfirm={() => void confirm(members)}
              />
            ))}
          </ul>
        </>
      ) : null}

      {quiet.length > 0 ? (
        <QuietSheets
          sheets={quiet}
          progress={progress}
          notes={notes}
          onConfirm={(sheets) => void confirm(sheets, true)}
        />
      ) : null}

      {data.checking > 0 ? (
        <p className="text-caption text-muted-foreground">
          {data.checking === 1
            ? i18nT(
                "1 new or changed record is being checked. It shows up again on its own in a few minutes.",
              )
            : i18nT(
                "{count} new or changed records are being checked. They show up again on its own in a few minutes.",
                { count: data.checking },
              )}
        </p>
      ) : null}
    </section>
  );
}
