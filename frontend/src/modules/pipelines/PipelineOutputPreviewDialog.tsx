import { usePipelineOutputRows } from "./usePipelineOutputRows";
import { IconExternalLink, IconFileText, IconTable } from "@tabler/icons-react";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { CollaboraEditor } from "@/modules/document-workspaces/CollaboraEditor";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ReadOnlyWorkbookView } from "@/modules/spreadsheet/ReadOnlyWorkbookView";
import { rowsToReadOnlyWorkbookSnapshot } from "@/modules/spreadsheet/readOnlyWorkbookSnapshot";
import { ArtifactPreviewModal } from "@/modules/research-agent/preview/ArtifactPreviewModal";

import {
  pipelineOutputDownloadOptions,
  pipelineOutputDownloadUrl,
  pipelineOutputInlineUrl,
  type ManagedPipelineOutputDownloadFormat,
} from "./managedPipelineRunsApi";
import {
  columnsFromRows,
  isOperationRunOutput,
  type PipelineOutputPreview,
} from "./pipelineOutputPreviews";
import { OperationRunPreviewCards } from "./OperationRunPreviewCards";
import { LiveTablePreview } from "./LiveTablePreview";
import { useI18n, getActiveLocale } from "@/lib/i18n";

export type TestOutputPreview = PipelineOutputPreview;

export function PipelineOutputPreviewList({
  outputs,
  onOpenPreview,
  compact = false,
}: {
  outputs: PipelineOutputPreview[];
  onOpenPreview: (index: number) => void;
  compact?: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (outputs.length === 0) return null;
  return (
    <div
      className={
        compact ? "space-y-1.5" : "mt-3 space-y-2 border-t border-border pt-3"
      }
    >
      {!compact ? (
        <div className="text-xs font-medium text-muted-foreground">
          {i18nRich("Outputs ( {value0} )", {
            value0: outputs.length.toLocaleString(getActiveLocale()),
          })}
        </div>
      ) : null}
      {/* Bound the list so a fan-out run (e.g. one document per web page, which
          can be thousands of outputs) stays scrollable instead of pushing the
          rest of the panel off-screen. */}
      <div
        className={`space-y-2 overflow-y-auto pr-1 ${compact ? "max-h-48" : "max-h-72"}`}
      >
        {outputs.map((output, index) => (
          <div
            key={`${output.label}:${index}`}
            className="flex min-w-0 items-center gap-2 rounded border border-border bg-background px-2 py-1.5"
          >
            {output.kind === "document" ? (
              <IconFileText
                className="h-4 w-4 shrink-0 text-muted-foreground"
                aria-hidden
              />
            ) : (
              <IconTable
                className="h-4 w-4 shrink-0 text-muted-foreground"
                aria-hidden
              />
            )}
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-medium">{output.label}</div>
              <div className="text-caption text-muted-foreground">
                {output.kind === "document"
                  ? i18nT("Document output")
                  : output.rowCount === null
                    ? i18nT("{value0} rows", {
                        value0:
                          output.rows.length.toLocaleString(getActiveLocale()),
                      })
                    : i18nT("{value0} rows", {
                        value0:
                          output.rowCount.toLocaleString(getActiveLocale()),
                      })}
              </div>
            </div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 shrink-0"
              onClick={() => onOpenPreview(index)}
            >
              {i18nT("View")}
            </Button>
          </div>
        ))}
      </div>
    </div>
  );
}

export function PipelineOutputPreviewDialog({
  output,
  open,
  onOpenChange,
}: {
  output: PipelineOutputPreview | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // Keyed by output so switching previews returns to the card view
  // without a state-resetting effect.
  const [rawTableFor, setRawTableFor] = useState<string | null>(null);
  const hydrationKey = output
    ? `${output.runId ?? ""}:${output.nodeKey ?? ""}:${output.outputIndex ?? ""}`
    : "";
  const downloadLocator = output && hasDownloadLocator(output) ? output : null;
  const downloadRunId = downloadLocator?.runId ?? null;
  const downloadNodeKey = downloadLocator?.nodeKey ?? null;
  const downloadOutputIndex = downloadLocator?.outputIndex ?? null;
  const liveTableId =
    output?.live &&
    output.asset.asset_kind === "datatable" &&
    typeof output.asset.asset_id === "string"
      ? output.asset.asset_id
      : null;
  const needsHydration =
    output && !liveTableId ? needsFullTableHydration(output) : false;
  const hydration = usePipelineOutputRows(
    open,
    needsHydration,
    downloadRunId,
    downloadNodeKey,
    downloadOutputIndex,
    hydrationKey,
  );
  const hydratedRows =
    needsHydration && hydration?.key === hydrationKey ? hydration.rows : null;
  const hydrateError =
    needsHydration && hydration?.key === hydrationKey ? hydration.error : null;
  const hydrating =
    needsHydration &&
    hydrateError === null &&
    hydratedRows === null &&
    output?.kind === "table" &&
    downloadLocator !== null;
  const columns = useMemo(() => {
    if (hydratedRows) return columnsFromRows(hydratedRows);
    return output?.columns ?? [];
  }, [hydratedRows, output?.columns]);
  const rows = useMemo(
    () => hydratedRows ?? output?.rows ?? [],
    [hydratedRows, output?.rows],
  );
  const text = output?.text ?? "";
  const operationRunRows =
    output?.kind === "table" && isOperationRunOutput(output.asset)
      ? rows
      : null;
  const showRawTable = rawTableFor === hydrationKey;
  // Univer treats a new snapshot object as a different workbook and performs a
  // full teardown/reboot. Pipeline canvases re-render while run activity and
  // the adjacent transcript stream, so keep the snapshot identity stable until
  // the selected output or its hydrated rows actually change.
  const tableWorkbook = useMemo(
    () =>
      output?.kind === "table"
        ? rowsToReadOnlyWorkbookSnapshot(output.label, columns, rows)
        : null,
    [columns, output?.kind, output?.label, rows],
  );
  const downloadOptions = output ? outputDownloadOptions(output, i18nT) : [];
  const canInlinePdf = downloadOptions.some(
    (option) => option.format === "pdf",
  );
  // pdf/image only: text and anything else falls back to the text preview.
  // Never inline arbitrary content types because file outputs carry
  // agent-supplied MIME types and rendering them same-origin would execute
  // agent HTML.
  const inlineOriginalType =
    typeof output?.asset.content_type === "string" &&
    /^(application\/pdf|image\/)/.test(output.asset.content_type);
  const inlineFormat = canInlinePdf
    ? "pdf"
    : inlineOriginalType
      ? "original"
      : null;
  const pdfPreviewUrl =
    output?.kind === "document" && downloadLocator && inlineFormat
      ? pipelineOutputInlineUrl(
          downloadLocator.runId,
          downloadLocator.nodeKey,
          downloadLocator.outputIndex,
          inlineFormat,
        )
      : null;
  const materializedFilePreview = output
    ? materializedFileArtifactPreview(output)
    : null;
  const materializedDocumentWorkspacePreview = output
    ? materializedDocumentWorkspace(output)
    : null;

  if (materializedFilePreview) {
    return (
      <ArtifactPreviewModal
        open={open}
        onOpenChange={onOpenChange}
        projectId={materializedFilePreview.projectId}
        fileId={materializedFilePreview.fileId}
        filename={materializedFilePreview.filename}
        displayName={materializedFilePreview.displayName}
      />
    );
  }

  if (materializedDocumentWorkspacePreview) {
    return (
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="flex h-[88vh] max-h-[88vh] w-[96vw] max-w-[96vw] flex-col gap-0 overflow-hidden p-0 sm:max-w-[96vw]">
          <DialogHeader className="border-b px-4 py-2.5">
            <DialogTitle className="truncate text-sm">
              {materializedDocumentWorkspacePreview.displayName}
            </DialogTitle>
            <DialogDescription>
              {i18nT("Materialized document workspace from this run.")}
            </DialogDescription>
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-hidden bg-background">
            <CollaboraEditor
              workspaceId={materializedDocumentWorkspacePreview.workspaceId}
              viewOnly
            />
          </div>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[82vh] sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>{output?.label ?? i18nT("Output")}</DialogTitle>
          <DialogDescription>
            {i18nT("Output delivered by this run.")}
          </DialogDescription>
        </DialogHeader>
        {output?.kind === "document" ? (
          <div className="max-h-[60vh] overflow-auto rounded border border-border bg-muted/20">
            {pdfPreviewUrl ? (
              <iframe
                src={pdfPreviewUrl}
                title={i18nT("{value0} PDF preview", { value0: output.label })}
                className="h-[60vh] w-full bg-background"
              />
            ) : (
              <DocumentPreviewPage text={text} />
            )}
          </div>
        ) : liveTableId ? (
          <LiveTablePreview datatableId={liveTableId} />
        ) : hydrating ? (
          <div className="rounded border border-border bg-muted/20 px-3 py-8 text-center text-sm text-muted-foreground">
            {i18nT("Loading full table preview...")}
          </div>
        ) : hydrateError ? (
          <div className="rounded border border-destructive/40 bg-destructive/5 px-3 py-6 text-center text-sm text-destructive">
            {hydrateError}
          </div>
        ) : operationRunRows && !showRawTable ? (
          <OperationRunPreviewCards
            rows={operationRunRows}
            projectId={output?.projectId}
          />
        ) : tableWorkbook ? (
          <div className="h-[60vh] overflow-hidden rounded border border-border bg-background">
            <ReadOnlyWorkbookView snapshot={tableWorkbook} />
          </div>
        ) : (
          <div className="rounded border border-border bg-muted/20 px-3 py-6 text-center text-sm text-muted-foreground">
            {i18nT("No preview rows returned.")}
          </div>
        )}
        {output ? (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {operationRunRows ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    setRawTableFor(showRawTable ? null : hydrationKey)
                  }
                >
                  {showRawTable ? i18nT("Show cards") : i18nT("Show raw table")}
                </Button>
              ) : null}
              {downloadLocator
                ? downloadOptions.map((option) => (
                    <Button
                      key={option.format}
                      asChild
                      size="sm"
                      variant="outline"
                    >
                      {i18nRich("<tag0> Download {value0} </tag0>", {
                        value0: option.label,
                        tag0: (chunks) => (
                          <a
                            href={pipelineOutputDownloadUrl(
                              downloadLocator.runId,
                              downloadLocator.nodeKey,
                              downloadLocator.outputIndex,
                              option.format,
                            )}
                          >
                            {chunks}
                          </a>
                        ),
                      })}
                    </Button>
                  ))
                : null}
            </div>
            {output.href ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <Button asChild size="sm">
                  <a href={output.href} target="_blank" rel="noreferrer">
                    <IconExternalLink className="h-3.5 w-3.5" aria-hidden />
                    {i18nRich("Open asset")}
                  </a>
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function DocumentPreviewPage({ text }: { text: string }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="mx-auto my-4 min-h-[56vh] max-w-3xl bg-background px-12 py-10 text-sm leading-7 text-foreground shadow-sm">
      {text
        .split(/\n{2,}/)
        .map((paragraph) => paragraph.trim())
        .filter(Boolean)
        .map((paragraph, index) => (
          <p key={`${index}:${paragraph.slice(0, 24)}`} className="mb-4">
            {paragraph}
          </p>
        ))}
      {!text.trim() ? (
        <p className="text-muted-foreground">
          {i18nT("No document preview text was returned.")}
        </p>
      ) : null}
    </div>
  );
}

function hasDownloadLocator(
  output: PipelineOutputPreview,
): output is PipelineOutputPreview & {
  runId: string;
  nodeKey: string;
  outputIndex: number;
} {
  return Boolean(
    output.runId && output.nodeKey && output.outputIndex !== undefined,
  );
}

function needsFullTableHydration(output: PipelineOutputPreview): boolean {
  if (output.kind !== "table") return false;
  if (output.asset.asset_kind !== "datatable") return false;
  if (output.truncated) return true;
  if (
    output.rows.length === 0 &&
    (typeof output.asset.asset_id === "string" ||
      typeof output.asset.source_asset_id === "string")
  ) {
    return true;
  }
  return output.rowCount !== null && output.rowCount > output.rows.length;
}

function outputDownloadOptions(
  output: PipelineOutputPreview,
  translate: ReturnType<typeof useI18n>["t"],
): Array<{
  format: ManagedPipelineOutputDownloadFormat;
  label: string;
}> {
  if (!hasDownloadLocator(output)) return [];
  return pipelineOutputDownloadOptions(output.asset)
    .slice(0, 4)
    .map((option) => ({ ...option, label: translate(option.label) }));
}

function materializedFileArtifactPreview(output: PipelineOutputPreview): {
  projectId: string;
  fileId: string;
  filename: string | null;
  displayName: string;
} | null {
  if (output.asset.asset_kind !== "file") return null;
  if (output.asset.materialized === false) return null;
  if (typeof output.projectId !== "string" || !output.projectId) return null;
  if (typeof output.asset.asset_id !== "string" || !output.asset.asset_id)
    return null;
  const filename =
    typeof output.asset.filename === "string"
      ? output.asset.filename
      : typeof output.asset.name === "string"
        ? output.asset.name
        : null;
  const displayName =
    typeof output.asset.display_name === "string" &&
    output.asset.display_name.trim()
      ? output.asset.display_name
      : filename || output.label;
  return {
    projectId: output.projectId,
    fileId: output.asset.asset_id,
    filename,
    displayName,
  };
}

function materializedDocumentWorkspace(output: PipelineOutputPreview): {
  workspaceId: string;
  displayName: string;
} | null {
  if (output.asset.asset_kind !== "document_workspace") return null;
  if (output.asset.materialized === false) return null;
  if (typeof output.asset.asset_id !== "string" || !output.asset.asset_id) {
    return null;
  }
  return {
    workspaceId: output.asset.asset_id,
    displayName:
      typeof output.asset.display_name === "string" &&
      output.asset.display_name.trim()
        ? output.asset.display_name
        : output.label,
  };
}
