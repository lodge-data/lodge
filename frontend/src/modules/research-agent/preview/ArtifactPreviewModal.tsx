import { IconDownload, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { ReadOnlyWorkbookView } from "@/modules/spreadsheet/ReadOnlyWorkbookView";
import { rowsToReadOnlyWorkbookSnapshot } from "@/modules/spreadsheet/readOnlyWorkbookSnapshot";

import {
  fetchFileText,
  fetchRenderedPages,
  fetchWorkbookSnapshot,
  fileDownloadHref,
  previewModeForFilename,
  type RenderedPages,
} from "./filePreview";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ArtifactPreviewModal({
  open,
  onOpenChange,
  projectId,
  fileId,
  filename,
  displayName,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  fileId: string;
  filename: string | null;
  displayName: string;
}) {
  const { t: i18nT } = useI18n();
  const mode = previewModeForFilename(filename);
  // Spreadsheets need the full viewport width to be legible; documents read
  // better bounded. Univer also renders popups/overlays (incl. the sheet-tab
  // strip) into document.body, outside DialogContent's DOM subtree, so Radix
  // treats those clicks as outside-dismiss — suppress it for the workbook
  // viewer only (Escape and the X button still close it).
  const isWorkbook = mode === "workbook";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        onInteractOutside={
          isWorkbook ? (event) => event.preventDefault() : undefined
        }
        className={cn(
          "flex h-[88vh] max-h-[88vh] flex-col gap-0 overflow-hidden p-0",
          // DialogContent's base carries `sm:max-w-lg`; override at the same
          // breakpoint or it caps every real viewport back to 512px.
          isWorkbook
            ? "w-[96vw] max-w-[96vw] sm:max-w-[96vw]"
            : "w-[92vw] max-w-5xl sm:max-w-5xl",
        )}
      >
        <DialogHeader className="flex-row items-center justify-between border-b px-4 py-2.5">
          <DialogTitle className="truncate text-sm">{displayName}</DialogTitle>
          <a
            href={fileDownloadHref(projectId, fileId)}
            className="mr-6 inline-flex shrink-0 items-center gap-1 rounded border px-2 py-1 text-xs text-muted-foreground no-underline hover:text-foreground"
            download={filename ?? undefined}
          >
            <IconDownload className="h-3.5 w-3.5" aria-hidden />
            {i18nT("Download")}
          </a>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-hidden bg-muted/20">
          {open && (
            <PreviewBody
              mode={mode}
              projectId={projectId}
              fileId={fileId}
              filename={filename}
            />
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function PreviewBody({
  mode,
  projectId,
  fileId,
  filename,
}: {
  mode: ReturnType<typeof previewModeForFilename>;
  projectId: string;
  fileId: string;
  filename: string | null;
}) {
  const { t: i18nT } = useI18n();
  switch (mode) {
    case "pages":
      return <PagesViewer projectId={projectId} fileId={fileId} />;
    case "workbook":
      return <WorkbookViewer projectId={projectId} fileId={fileId} />;
    case "table":
      return (
        <DelimitedWorkbookViewer
          projectId={projectId}
          fileId={fileId}
          filename={filename}
        />
      );
    case "text":
      return <TextViewer projectId={projectId} fileId={fileId} />;
    default:
      return (
        <Centered>
          <a
            href={fileDownloadHref(projectId, fileId)}
            className="inline-flex items-center gap-1 rounded border px-3 py-1.5 text-sm no-underline hover:bg-muted"
            download={filename ?? undefined}
          >
            <IconDownload className="h-4 w-4" aria-hidden />
            {i18nT("Download to view")}
          </a>
        </Centered>
      );
  }
}

function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<{
    data: T | null;
    error: string | null;
    loading: boolean;
  }>({ data: null, error: null, loading: true });
  useEffect(() => {
    let cancelled = false;
    setState({ data: null, error: null, loading: true });
    fn()
      .then((data) => {
        if (!cancelled) setState({ data, error: null, loading: false });
      })
      .catch((err) => {
        if (!cancelled)
          setState({
            data: null,
            error:
              err instanceof Error ? err.message : defineSourceText("Failed to load preview."),
            loading: false,
          });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}

function PagesViewer({
  projectId,
  fileId,
}: {
  projectId: string;
  fileId: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { data, error, loading } = useAsync<RenderedPages>(
    () => fetchRenderedPages(projectId, fileId),
    [projectId, fileId],
  );
  if (loading) return <Loading label={defineSourceText("Rendering pages…")} />;
  if (error) return <ErrorView message={error} />;
  if (!data || data.pages.length === 0)
    return <ErrorView message={defineSourceText("No pages to preview.")} />;
  return (
    <div className="h-full overflow-y-auto px-4 py-4">
      <div className="mx-auto flex max-w-3xl flex-col items-center gap-4">
        {data.pages.map((src, i) => (
          <img
            key={i}
            src={src}
            alt={i18nT("Page {value0}", { value0: i + 1 })}
            className="w-full rounded border border-border bg-white shadow-sm"
          />
        ))}
        {data.truncated && (
          <div className="py-2 text-xs text-muted-foreground">
            {i18nRich(
              "Showing the first {value0} of {value1} pages. Download to see the rest.",
              { value0: data.pages.length, value1: data.total_pages },
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function WorkbookViewer({
  projectId,
  fileId,
}: {
  projectId: string;
  fileId: string;
}) {
  const { data, error, loading } = useAsync<Record<string, unknown>>(
    () => fetchWorkbookSnapshot(projectId, fileId),
    [projectId, fileId],
  );
  if (loading) return <Loading label={defineSourceText("Opening workbook…")} />;
  if (error) return <ErrorView message={error} />;
  if (!data) return <ErrorView message={defineSourceText("No workbook to preview.")} />;
  return <ReadOnlyWorkbookView snapshot={data} />;
}

function DelimitedWorkbookViewer({
  projectId,
  fileId,
  filename,
}: {
  projectId: string;
  fileId: string;
  filename: string | null;
}) {
  const { data, error, loading } = useAsync<string>(
    () => fetchFileText(projectId, fileId),
    [projectId, fileId],
  );
  if (loading) return <Loading label={defineSourceText("Loading table…")} />;
  if (error) return <ErrorView message={error} />;
  const rows = parseDelimited(
    data ?? "",
    filename?.toLowerCase().endsWith(".tsv") ? "\t" : ",",
  );
  if (rows.length === 0) return <ErrorView message={defineSourceText("Empty file.")} />;
  const [header, ...body] = rows;
  const columns = header.map(
    (column, index) => column || `Column ${index + 1}`,
  );
  const records = body.map((row) =>
    Object.fromEntries(
      columns.map((column, index) => [column, row[index] ?? ""]),
    ),
  );
  const snapshot = rowsToReadOnlyWorkbookSnapshot(
    filename ?? "Table preview",
    columns,
    records,
  );
  if (!snapshot) return <ErrorView message={defineSourceText("Empty file.")} />;
  return <ReadOnlyWorkbookView snapshot={snapshot} />;
}

function TextViewer({
  projectId,
  fileId,
}: {
  projectId: string;
  fileId: string;
}) {
  const { data, error, loading } = useAsync<string>(
    () => fetchFileText(projectId, fileId),
    [projectId, fileId],
  );
  if (loading) return <Loading label={defineSourceText("Loading…")} />;
  if (error) return <ErrorView message={error} />;
  return (
    <pre className="h-full overflow-auto whitespace-pre-wrap break-words p-4 text-xs text-foreground">
      {data}
    </pre>
  );
}

function Loading({ label }: { label: string }) {
  return (
    <Centered>
      <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {label}
      </span>
    </Centered>
  );
}

function ErrorView({ message }: { message: string }) {
  return (
    <Centered>
      <span className="px-4 text-center text-sm text-destructive">
        {message}
      </span>
    </Centered>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center">{children}</div>
  );
}

/** Minimal RFC-4180-ish delimited parser: handles quoted fields with embedded
 *  separators, quotes ("") and newlines. Good enough for a read-only preview. */
function parseDelimited(text: string, separator: "," | "\t"): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === separator) {
      row.push(field);
      field = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => r.some((c) => c.trim().length > 0));
}
