import { useState } from "react";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT, useI18n } from "@/lib/i18n";
import {
  confirmEffect,
  heldRecordLinks,
  heldRecordName,
  heldRecordWhen,
  heldSummary,
  recordTypes,
  sheetTitle,
  type WaitingSheet,
} from "./hiddenRecords";

/** How far a run through several sheets has got. */
export interface ConfirmProgress {
  done: number;
  total: number;
}

const awaitsMe = (sheet: WaitingSheet) =>
  sheet.state === "needs_confirmation" && sheet.can_confirm;

function Toggle({
  open,
  label,
  onClick,
}: {
  open: boolean;
  label: string;
  onClick: () => void;
}) {
  return (
    <Button
      type="button"
      size="sm"
      variant="ghost"
      aria-expanded={open}
      onClick={onClick}
      className="rounded-md text-xs text-muted-foreground"
    >
      {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
      {open ? i18nT("Hide") : label}
    </Button>
  );
}

/** Records one sheet hides: who they are first, then the button that shows them. */
export function HiddenSheetRow({
  sheet,
  busy,
  note,
  onConfirm,
}: {
  sheet: WaitingSheet;
  busy: boolean;
  note: string;
  onConfirm: () => void;
}) {
  const { locale } = useI18n();
  const [open, setOpen] = useState(false);
  const held = sheet.held ?? [];
  const unlisted = sheet.records - held.length;
  const source = sheet.edited_in_lodge
    ? i18nT("Added or changed in Lodge")
    : i18nT("From the sheet {name}", { name: sheet.name });
  return (
    <li className="flex min-w-0 flex-col" data-testid="hidden-sheet-row">
      <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-3">
        <div className="grid min-w-0 flex-1 gap-0.5">
          <p className="min-w-0 break-words text-[13px] font-semibold text-foreground">
            {held.length > 0 ? heldSummary(sheet) : recordTypes(sheet)}
          </p>
          <p className="min-w-0 break-words text-label text-muted-foreground">
            {source}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {held.length > 0 ? (
            <Toggle
              open={open}
              label={i18nT("Details")}
              onClick={() => setOpen((current) => !current)}
            />
          ) : null}
          {awaitsMe(sheet) ? (
            <Button
              type="button"
              size="sm"
              disabled={busy}
              onClick={onConfirm}
              className="min-w-28 rounded-md"
            >
              {busy
                ? i18nT("Saving…")
                : sheet.records === 1
                  ? i18nT("Show it")
                  : i18nT("Show them")}
            </Button>
          ) : (
            <span role="status" className="text-label text-muted-foreground">
              {sheet.state === "needs_confirmation"
                ? i18nT("A project admin has to check these")
                : i18nT("Saved. Showing up in a few minutes")}
            </span>
          )}
        </div>
      </div>
      {note ? (
        <p role="alert" className="px-3.5 pb-2.5 text-label text-destructive">
          {note}
        </p>
      ) : null}
      {open ? (
        <div
          className="flex min-w-0 flex-col gap-2 border-t border-border/60 px-3.5 py-2.5 text-label"
          data-testid="held-record-list"
        >
          <ul className="m-0 flex max-h-72 list-none flex-col gap-1.5 overflow-y-auto p-0">
            {held.map((record) => (
              <li
                key={`${record.kind}:${record.id}`}
                className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3"
              >
                <span className="min-w-0 break-words text-foreground">
                  {heldRecordName(record)}
                </span>
                <span className="min-w-0 break-words text-caption text-muted-foreground">
                  {[heldRecordLinks(record), heldRecordWhen(record, locale)]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </li>
            ))}
          </ul>
          {unlisted > 0 ? (
            <p className="text-caption text-muted-foreground">
              {unlisted === 1
                ? i18nT("1 more is not listed.")
                : i18nT("{count} more are not listed.", { count: unlisted })}
            </p>
          ) : null}
          <p className="text-muted-foreground">{confirmEffect(sheet)}</p>
        </div>
      ) : null}
    </li>
  );
}

/**
 * Sheets that hide nothing, as one line with one button. Their names are
 * there for whoever wants them; nobody has to read 25 rows to press once.
 */
export function QuietSheets({
  sheets,
  progress,
  notes,
  onConfirm,
}: {
  sheets: WaitingSheet[];
  progress: ConfirmProgress | null;
  notes: Record<string, string>;
  onConfirm: (sheets: WaitingSheet[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const mine = sheets.filter(awaitsMe);
  const others = sheets.filter(
    (sheet) => sheet.state === "needs_confirmation" && !sheet.can_confirm,
  );
  // Counted over the whole run, so the line does not change under the reader.
  const left = progress ? progress.total : mine.length;
  const title =
    left > 0
      ? i18nT(
          "{count, plural, one {1 sheet needs} other {{count} sheets need}} a one-time OK",
          { count: left },
        )
      : others.length > 0
        ? i18nT(
            "{count, plural, one {1 sheet needs} other {{count} sheets need}} an OK from a project admin",
            { count: others.length },
          )
        : i18nT("Saved. Lodge is finishing the sheets you confirmed");
  const failed = sheets.filter((sheet) => notes[sheet.key]);
  return (
    <div
      className="flex min-w-0 flex-col rounded-lg border border-border bg-card"
      data-testid="quiet-sheets"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-3">
        <div className="grid min-w-0 flex-1 gap-0.5">
          <p className="text-[13px] font-semibold text-foreground">{title}</p>
          <p className="text-label text-muted-foreground">
            {left > 0 || others.length > 0
              ? i18nT(
                  "Nothing is hidden. They still work, but their next updates wait for this.",
                )
              : i18nT("Nothing for you to do. This takes a few minutes.")}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <Toggle
            open={open}
            label={i18nT("See which")}
            onClick={() => setOpen((current) => !current)}
          />
          {left > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={progress !== null}
              onClick={() => onConfirm(mine)}
              className="min-w-28 rounded-md tabular-nums"
            >
              {progress
                ? i18nT("Saving {done} of {total}", {
                    done: progress.done + 1,
                    total: progress.total,
                  })
                : left === 1
                  ? i18nT("OK it")
                  : i18nT("OK all {count}", { count: left })}
            </Button>
          ) : null}
        </div>
      </div>
      {failed.length > 0 ? (
        <ul
          role="alert"
          className="m-0 flex list-none flex-col gap-1 px-3.5 pb-2.5 text-label text-destructive"
        >
          {failed.map((sheet) => (
            <li key={sheet.key} className="break-words">
              {i18nT("{sheet}: {problem}", {
                sheet: sheetTitle(sheet),
                problem: notes[sheet.key] ?? "",
              })}
            </li>
          ))}
        </ul>
      ) : null}
      {open ? (
        <ul className="m-0 flex max-h-72 list-none flex-col gap-1.5 overflow-y-auto border-t border-border/60 px-3.5 py-2.5 text-label">
          {sheets.map((sheet) => (
            <li
              key={sheet.key}
              className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3"
            >
              <span className="min-w-0 break-words text-foreground">
                {sheetTitle(sheet)}
              </span>
              <span className="text-caption text-muted-foreground">
                {sheet.state !== "needs_confirmation"
                  ? i18nT("Saved")
                  : sheet.updates_paused
                    ? i18nT("Updates paused")
                    : null}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
