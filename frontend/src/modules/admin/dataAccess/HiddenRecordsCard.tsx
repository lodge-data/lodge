import { defineSourceText as i18nT, useI18n } from "@/lib/i18n";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  IconChevronDown,
  IconChevronRight,
  IconLock,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { ErrorNote } from "@/components/ui/section";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { accessChangesPath } from "@/modules/viewAs/unapprovedChanges";
import { accessRequest, messageOf, type AccessContext } from "./api";
import {
  confirmEffect,
  confirmOutcome,
  hasWaitingSheets,
  heldRecordLinks,
  heldRecordName,
  heldRecordWhen,
  recordTypes,
  SHEET_CONFIRMED_EVENT,
  sheetTitle,
  type ConfirmResult,
  type HeldRecord,
  type WaitingSheet,
  type WaitingSheets,
} from "./hiddenRecords";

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
  const [busy, setBusy] = useState<string | null>(null);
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
      setBusy(sheet.key);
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
        if (result.confirmed > 0)
          window.dispatchEvent(new Event(SHEET_CONFIRMED_EVENT));
      } catch (cause) {
        setNotes((current) => ({ ...current, [sheet.key]: messageOf(cause) }));
      }
    },
    [context],
  );
  /** One at a time, so each sheet keeps its own answer and one refusal stops no other. */
  const confirm = useCallback(
    async (sheets: WaitingSheet[]) => {
      try {
        for (const sheet of sheets) await confirmOne(sheet);
      } finally {
        setBusy(null);
        reload();
      }
    },
    [confirmOne, reload],
  );

  if (!visible || !data || (!hasWaitingSheets(data) && !error)) return null;
  // A sheet that hides records changed something: it is looked at on its own.
  const routine = data.sheets.filter(
    (sheet) =>
      sheet.state === "needs_confirmation" &&
      sheet.can_confirm &&
      sheet.records === 0,
  );
  const heading =
    data.hidden === 0
      ? i18nT("Sheet updates are waiting for confirmation")
      : data.hidden === 1
        ? i18nT("1 record is hidden right now")
        : i18nT("{count} records are hidden right now", {
            count: data.hidden,
          });

  if (mode === "link") {
    if (!hasWaitingSheets(data)) return null;
    const sheetNames = data.sheets.map(sheetTitle).join(", ");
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
                {sheetNames
                  ? i18nT(
                      "Held until confirmed in Access because access rules depend on {sheets}.",
                      { sheets: sheetNames },
                    )
                  : i18nT(
                      "Held until confirmed in Access because access rules depend on these sheets.",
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

  return (
    <section
      aria-label={i18nT("Hidden records")}
      data-testid="hidden-records-card"
      data-mode="inline"
      className="flex min-w-0 flex-col gap-2"
    >
      <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="text-label font-medium text-muted-foreground">
            {heading}
          </h2>
          {data.sheets.length > 0 ? (
            <span className="rounded-full bg-foreground/[0.08] px-1.5 py-0.5 text-caption font-semibold tabular-nums text-foreground">
              {data.sheets.length}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-3">
          <p className="text-caption text-muted-foreground">
            {i18nT(
              "Held until confirmed because access rules depend on these sheets.",
            )}
          </p>
          {routine.length > 1 ? (
            <Button
              type="button"
              size="sm"
              disabled={busy !== null}
              onClick={() => void confirm(routine)}
              className="rounded-md"
            >
              {busy !== null
                ? i18nT("Confirming…")
                : i18nT("Confirm all {count}", { count: routine.length })}
            </Button>
          ) : null}
        </div>
      </div>

      {error ? <ErrorNote>{error}</ErrorNote> : null}

      {data.sheets.length > 0 ? (
        // Scrolls on its own: the page around it does not, so a long list would
        // cut off its last sheets and push the rest of the tab out of view.
        <div
          data-testid="waiting-sheet-list"
          className="max-h-[40vh] divide-y divide-border/70 overflow-y-auto rounded-lg border border-border bg-card"
        >
          {data.sheets.map((sheet) => (
            <SheetRow
              key={sheet.key}
              sheet={sheet}
              busy={busy === sheet.key}
              waiting={busy !== null}
              note={notes[sheet.key] ?? ""}
              onConfirm={() => void confirm([sheet])}
            />
          ))}
        </div>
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

function SheetRow({
  sheet,
  busy,
  waiting,
  note,
  onConfirm,
}: {
  sheet: WaitingSheet;
  busy: boolean;
  /** Another confirmation is still being sent. */
  waiting: boolean;
  note: string;
  onConfirm: () => void;
}) {
  const held = sheet.held ?? [];
  // A sheet waiting on this person opens on the records it holds: the count
  // alone does not say whether to trust the change.
  const [open, setOpen] = useState(
    sheet.state === "needs_confirmation" && held.length > 0,
  );
  const badgeText =
    sheet.updates_paused && sheet.records === 0
      ? i18nT("Updates paused")
      : sheet.records === 0
        ? i18nT("Nothing hidden yet")
        : sheet.records === 1
          ? i18nT("1 record hidden")
          : i18nT("{count} records hidden", { count: sheet.records });

  const statusLine =
    sheet.state === "confirming"
      ? i18nT("Confirming now. The records show up again in a few minutes.")
      : sheet.state === "releasing"
        ? i18nT("Confirmed. The records show up again in a few minutes.")
        : sheet.can_confirm
          ? sheet.edited_in_lodge
            ? i18nT(
                "Records were added or changed in Lodge after access rules were last confirmed.",
              )
            : sheet.updates_paused
              ? i18nT(
                  "Updates paused until you confirm the latest changes to this sheet.",
                )
              : sheet.records === 0
                ? i18nT(
                    "An access rule or this sheet's setup changed. Confirm it once to keep its updates coming.",
                  )
                : i18nT(
                    "Confirm if you trust the latest changes to show records and resume sync.",
                  )
          : i18nT("Ask a project admin who manages access to confirm this.");

  const hasDetails =
    held.length > 0 || sheet.rules.length > 0 || sheet.types.length > 0;

  return (
    <div className="flex min-w-0 flex-col">
      <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-3">
        <div className="grid min-w-0 flex-1 gap-0.5">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <p className="min-w-0 break-words text-[13px] font-semibold text-foreground">
              {sheetTitle(sheet)}
            </p>
            <span className="inline-flex shrink-0 items-center rounded bg-amber-500/10 px-1.5 py-0.5 text-caption font-medium text-amber-700 dark:text-amber-400">
              {badgeText}
              {sheet.types.length > 0 ? `: ${recordTypes(sheet)}` : ""}
            </span>
          </div>
          <p className="text-label text-muted-foreground">{statusLine}</p>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {hasDetails ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-expanded={open}
              onClick={() => setOpen((current) => !current)}
              className="rounded-md text-xs text-muted-foreground"
            >
              {open ? (
                <IconChevronDown size={14} />
              ) : (
                <IconChevronRight size={14} />
              )}
              {open ? i18nT("Hide") : i18nT("Inspect")}
            </Button>
          ) : null}
          {sheet.state === "needs_confirmation" && sheet.can_confirm ? (
            <Button
              type="button"
              size="sm"
              disabled={waiting}
              onClick={onConfirm}
              className="rounded-md"
            >
              {busy
                ? i18nT("Confirming…")
                : sheet.records === 0
                  ? i18nT("Confirm this sheet")
                  : i18nT("Confirm and show them")}
            </Button>
          ) : null}
        </div>
      </div>

      {note ? (
        <p role="status" className="px-3.5 pb-2.5 text-label text-foreground">
          {note}
        </p>
      ) : null}

      {open && hasDetails ? (
        <div className="flex flex-col gap-3 border-t border-border/60 px-3.5 py-2.5">
          <HeldRecordList sheet={sheet} held={held} />
          <div className="grid gap-3 sm:grid-cols-2">
            {sheet.types.length > 0 ? (
              <div className="flex min-w-0 flex-col gap-1">
                <span className="text-caption font-medium text-muted-foreground">
                  {i18nT("Hidden records")}
                </span>
                <ul className="m-0 flex list-none flex-col gap-1 p-0 text-label">
                  {sheet.types.map((item) => (
                    <li
                      key={item.type}
                      className="flex items-center justify-between gap-2 rounded bg-surface-sunken px-2.5 py-1"
                    >
                      <span className="min-w-0 truncate capitalize">
                        {item.type.replace(/_/g, " ")}
                      </span>
                      <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
                        {item.records}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {sheet.rules.length > 0 ? (
              <div className="flex min-w-0 flex-col gap-1">
                <span className="text-caption font-medium text-muted-foreground">
                  {i18nT("What uses it")}
                </span>
                <ul className="m-0 flex list-none flex-col gap-1 p-0 text-label">
                  {sheet.rules.map((rule) => (
                    <li
                      key={rule.id}
                      className="flex items-center justify-between gap-2 rounded bg-surface-sunken px-2.5 py-1"
                    >
                      <span className="min-w-0 break-words">{rule.name}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function HeldRecordList({
  sheet,
  held,
}: {
  sheet: WaitingSheet;
  held: HeldRecord[];
}) {
  const { locale } = useI18n();
  if (sheet.held === null) {
    return sheet.records > 0 ? (
      <p className="text-label text-muted-foreground">
        {i18nT(
          "Only someone who can confirm this sheet sees which records it holds.",
        )}
      </p>
    ) : null;
  }
  if (held.length === 0) return null;
  const unlisted = sheet.records - held.length;
  return (
    <div className="flex min-w-0 flex-col gap-1" data-testid="held-record-list">
      <span className="text-caption font-medium text-muted-foreground">
        {i18nT("Which records are hidden")}
      </span>
      <ul className="m-0 flex max-h-72 list-none flex-col gap-1 overflow-y-auto p-0 text-label">
        {held.map((record) => {
          const when = heldRecordWhen(record, locale);
          const links = heldRecordLinks(record);
          return (
            <li
              key={`${record.kind}:${record.id}`}
              className="flex min-w-0 flex-col gap-0.5 rounded bg-surface-sunken px-2.5 py-1.5"
            >
              <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3">
                <span className="min-w-0 break-words font-medium text-foreground">
                  {heldRecordName(record)}
                </span>
                <span className="shrink-0 text-caption text-muted-foreground">
                  <span className="capitalize">
                    {record.type.replace(/_/g, " ")}
                  </span>
                  {when ? ` · ${when}` : ""}
                </span>
              </div>
              {links ? (
                <span className="min-w-0 break-words text-caption text-muted-foreground">
                  {links}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
      {unlisted > 0 ? (
        <p className="text-caption text-muted-foreground">
          {unlisted === 1
            ? i18nT("1 more is not listed.")
            : i18nT("{count} more are not listed.", { count: unlisted })}
        </p>
      ) : null}
      <p className="text-label text-foreground">{confirmEffect(sheet)}</p>
    </div>
  );
}
