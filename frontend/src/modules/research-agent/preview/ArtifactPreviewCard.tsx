import { IconEye, IconFileText } from "@tabler/icons-react";
import { useState } from "react";

import { formatBytes } from "@/lib/format";
import type { DeliveredArtifact } from "@/modules/research-agent/deliveredArtifacts";

import { ArtifactPreviewModal } from "./ArtifactPreviewModal";
import { fileDownloadHref, previewModeForFilename } from "./filePreview";
import { useI18n } from "@/lib/i18n";

/**
 * Delivered-file card with a file-type icon and a "Full preview" that
 * opens an in-place modal viewer (rendered pages for docx/pdf, read-only Univer
 * for xlsx, a table for csv). Non-previewable files fall back to download.
 */
export function ArtifactPreviewCard({
  artifact,
  projectId,
}: {
  artifact: DeliveredArtifact;
  projectId: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(false);
  const mode = previewModeForFilename(artifact.filename);
  const previewable = mode !== "download";

  const subtitle = [
    artifact.sizeBytes ? formatBytes(artifact.sizeBytes) : null,
    artifact.renderedPages
      ? i18nT("{count, plural, one {# page} other {# pages}}", {
          count: artifact.renderedPages,
        })
      : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const revised = artifact.version !== null && artifact.version > 1;

  const inner = (
    <>
      <span className="relative flex h-20 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-white">
        <IconFileText className="h-6 w-6 text-muted-foreground" aria-hidden />
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-sm font-medium text-foreground">
          {i18nT(artifact.displayName)}
        </span>
        <span className="flex min-w-0 items-center gap-1 text-caption text-muted-foreground">
          {revised && (
            <span
              className="shrink-0 rounded bg-muted px-1 font-medium"
              title={i18nT("Revision {value0} of this deliverable", {
                value0: artifact.version,
              })}
            >
              {i18nRich("v {value0}", { value0: artifact.version })}
            </span>
          )}
          {subtitle && <span className="truncate">{subtitle}</span>}
        </span>
        {previewable && (
          <span className="mt-1 inline-flex items-center gap-1 text-caption font-medium text-primary">
            <IconEye className="h-3.5 w-3.5" aria-hidden />
            {i18nRich("Full preview")}
          </span>
        )}
      </span>
    </>
  );

  const cardClass =
    "flex max-w-[360px] min-w-0 items-center gap-3 rounded-md border border-border bg-background p-2.5 text-left shadow-sm transition hover:selection-glass";

  if (!previewable) {
    return (
      <a
        href={fileDownloadHref(projectId, artifact.assetId)}
        download={artifact.filename ?? undefined}
        className={`${cardClass} no-underline`}
        aria-label={i18nT("Download {value0}", {
          value0: i18nT(artifact.displayName),
        })}
      >
        {inner}
      </a>
    );
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={cardClass}
        aria-label={i18nT("Preview {value0}", {
          value0: i18nT(artifact.displayName),
        })}
      >
        {inner}
      </button>
      <ArtifactPreviewModal
        open={open}
        onOpenChange={setOpen}
        projectId={projectId}
        fileId={artifact.assetId}
        filename={artifact.filename}
        displayName={i18nT(artifact.displayName)}
      />
    </>
  );
}
