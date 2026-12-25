import type { LocalizedText } from "@/lib/i18n";
/**
 * The diff for one app-workspace edit, rendered inline in the conversation.
 *
 * The agent used to report a write as a line of prose and a file manifest,
 * which told an operator that something changed but never what. This renders
 * the actual hunks: line numbers on both sides, additions and removals tinted,
 * one collapsible section per file.
 *
 * The payload arrives on the UI half of the tool result (see
 * `split_tool_result_payload`); the model never sees it. Everything here is
 * already bounded server-side by `source_diff.py`, but the counts it reports
 * are the true ones, so a partial body still says how much it is not showing.
 */

import { useState } from "react";
import { IconChevronRight } from "@tabler/icons-react";
import { defineText, useI18n } from "@/lib/i18n";

type DiffLineKind = "context" | "add" | "remove";

interface DiffLine {
  kind: DiffLineKind;
  text: string;
  old: number | null;
  new: number | null;
}

interface DiffHunk {
  old_start: number;
  new_start: number;
  lines: DiffLine[];
}

interface FileDiff {
  path: string;
  status: "added" | "removed" | "modified";
  added: number;
  removed: number;
  hunks: DiffHunk[];
  body_omitted?: string;
}

export interface AppPatchChanges {
  files: FileDiff[];
  file_count: number;
  added: number;
  removed: number;
  files_omitted?: number;
  truncated?: boolean;
}

/**
 * Files expanded on arrival. A focused patch should read without a click;
 * a sweeping one should not push the rest of the conversation off screen.
 */
const AUTO_EXPAND_FILES = 3;
const AUTO_EXPAND_LINES = 120;

const STATUS_LABEL: Record<FileDiff["status"], LocalizedText> = {
  added: defineText("added"),
  removed: defineText("deleted"),
  modified: defineText("modified"),
};

const STATUS_CLASS: Record<FileDiff["status"], string> = {
  added: "text-green-600 dark:text-green-400",
  removed: "text-red-600 dark:text-red-400",
  modified: "text-muted-foreground",
};

const LINE_CLASS: Record<DiffLineKind, string> = {
  add: "bg-green-500/10 text-green-700 dark:text-green-300",
  remove: "bg-red-500/10 text-red-700 dark:text-red-300",
  context: "text-muted-foreground",
};

const MARKER: Record<DiffLineKind, string> = {
  add: "+",
  remove: "-",
  context: " ",
};

function countLines(file: FileDiff): number {
  return file.hunks.reduce((total, hunk) => total + hunk.lines.length, 0);
}

function DiffFile({
  file,
  defaultOpen,
}: {
  file: FileDiff;
  defaultOpen: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(defaultOpen);
  const hasBody = file.hunks.length > 0;

  return (
    <div className="border-t first:border-t-0">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-surface-hover"
      >
        <IconChevronRight
          aria-hidden="true"
          className={`h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform ${
            open ? "rotate-90" : ""
          }`}
        />
        <span className="truncate font-mono text-foreground">{file.path}</span>
        <span className={`shrink-0 text-caption ${STATUS_CLASS[file.status]}`}>
          {i18nT(STATUS_LABEL[file.status])}
        </span>
        <span className="ml-auto shrink-0 font-mono text-caption">
          {file.added > 0 && (
            <span className="text-green-600 dark:text-green-400">
              +{file.added}
            </span>
          )}
          {file.added > 0 && file.removed > 0 && " "}
          {file.removed > 0 && (
            <span className="text-red-600 dark:text-red-400">
              -{file.removed}
            </span>
          )}
        </span>
      </button>

      {open && (hasBody || file.body_omitted) && (
        <div className="border-t bg-background">
          {hasBody && (
            <div className="max-h-96 overflow-auto">
              <table className="w-full border-collapse font-mono text-caption leading-5">
                <tbody>
                  {file.hunks.map((hunk, hunkIndex) => (
                    /* Every hunk carries its position, including the first:
                       a body that opens at line 400 with no header gives no
                       clue where in the file it sits. A gap between hunks is
                       unrendered code, not adjacent code, so the later ones
                       also get a rule above them. */
                    <DiffHunkRows
                      key={`${hunk.old_start}-${hunk.new_start}-${hunkIndex}`}
                      hunk={hunk}
                      followsAGap={hunkIndex > 0}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {file.body_omitted && (
            <p className="border-t px-3 py-1.5 text-caption text-muted-foreground">
              {file.body_omitted}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function DiffHunkRows({
  hunk,
  followsAGap,
}: {
  hunk: DiffHunk;
  followsAGap: boolean;
}) {
  // A hunk that starts at line 1 with nothing before it needs no header: the
  // gutters already say where it is. One that follows a gap, or that opens
  // partway down a file, does -- otherwise the body just begins somewhere.
  const showHeader = followsAGap || hunk.old_start > 1 || hunk.new_start > 1;

  return (
    <>
      {showHeader && (
        <tr>
          <td
            colSpan={3}
            className={`bg-muted/40 px-3 py-0.5 text-caption text-muted-foreground ${
              followsAGap ? "border-y" : "border-b"
            }`}
          >
            @@ -{hunk.old_start} +{hunk.new_start} @@
          </td>
        </tr>
      )}
      {hunk.lines.map((line, index) => (
        <tr key={index} className={LINE_CLASS[line.kind]}>
          {/* Gutters are select-none so copying the diff yields code, not
              code with line numbers welded onto every line. */}
          <td className="w-10 select-none border-r px-1 text-right align-top text-muted-foreground/70">
            {line.old ?? ""}
          </td>
          <td className="w-10 select-none border-r px-1 text-right align-top text-muted-foreground/70">
            {line.new ?? ""}
          </td>
          <td className="whitespace-pre px-2 align-top">
            <span className="select-none pr-1">{MARKER[line.kind]}</span>
            {line.text}
          </td>
        </tr>
      ))}
    </>
  );
}

export function AppPatchDiff({
  changes,
  workspaceName,
}: {
  changes: AppPatchChanges;
  workspaceName?: string;
}) {
  const { t: i18nT } = useI18n();
  const files = Array.isArray(changes.files) ? changes.files : [];
  // A write that changed no file contents renders nothing rather than an
  // empty panel claiming an edit happened.
  if (files.length === 0 && !changes.files_omitted) return null;

  const totalLines = files.reduce((total, file) => total + countLines(file), 0);
  const autoExpand =
    files.length <= AUTO_EXPAND_FILES && totalLines <= AUTO_EXPAND_LINES;

  return (
    <div className="rounded-md border bg-muted/30 text-xs">
      <div className="flex items-center justify-between gap-2 px-3 py-1.5">
        <span className="truncate text-muted-foreground">
          {workspaceName
            ? i18nT(
                "{workspace} -- {count, plural, one {# file changed} other {# files changed}}",
                { workspace: workspaceName, count: changes.file_count },
              )
            : i18nT(
                "{count, plural, one {# file changed} other {# files changed}}",
                { count: changes.file_count },
              )}
        </span>
        <span className="shrink-0 font-mono text-caption">
          <span className="text-green-600 dark:text-green-400">
            +{changes.added}
          </span>{" "}
          <span className="text-red-600 dark:text-red-400">
            -{changes.removed}
          </span>
        </span>
      </div>

      <div className="border-t">
        {files.map((file) => (
          <DiffFile key={file.path} file={file} defaultOpen={autoExpand} />
        ))}
      </div>

      {changes.files_omitted ? (
        <p className="border-t px-3 py-1.5 text-caption text-muted-foreground">
          {i18nT(
            "{count, plural, one {# more file changed, not shown here. Open the workspace to see it.} other {# more files changed, not shown here. Open the workspace to see them.}}",
            {
              count: changes.files_omitted,
            },
          )}
        </p>
      ) : null}
    </div>
  );
}
