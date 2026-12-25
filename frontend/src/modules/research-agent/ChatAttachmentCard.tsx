import {
  ShellAlertTriangleIcon,
  ShellExternalLinkIcon,
  ShellFileIcon,
  ShellFileSpreadsheetIcon,
  ShellFileTextIcon,
  ShellPhotoIcon,
  ShellXIcon,
} from "@/components/layout/ShellIcons";
import { formatBytes } from "@/lib/format";
import { cn } from "@/lib/utils";

import type { AgentProjectAsset } from "./conversationAssetsApi";
import { useI18n, defineSourceText } from "@/lib/i18n";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";

export type ChatAttachmentStatus =
  "pending" | "uploading" | "attached" | "error";

export interface ChatAttachmentView {
  id: string;
  displayName: string;
  mimeType?: string | null;
  sizeBytes?: number | null;
  status?: ChatAttachmentStatus;
  error?: string | null;
  previewUrl?: string | null;
  asset?: AgentProjectAsset | null;
}

export function ChatAttachmentCard({
  attachment,
  projectId,
  compact = false,
  onRemove,
}: {
  attachment: ChatAttachmentView;
  projectId: string | null;
  compact?: boolean;
  onRemove?: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const href = attachment.asset
    ? assetHref(projectId, attachment.asset)
    : attachment.previewUrl;
  const status = attachment.status ?? "attached";
  const failed = status === "error";
  return (
    <div
      className={cn(
        "group/attachment flex min-w-0 items-center gap-2 rounded-lg border text-left transition-colors",
        compact
          ? "max-w-[260px] bg-muted/35 px-2 py-1"
          : "max-w-[300px] bg-muted/30 px-2.5 py-1.5",
        failed
          ? "border-destructive/40 bg-destructive/5"
          : "border-border/70",
      )}
    >
      <AttachmentThumb attachment={attachment} compact={compact} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-xs font-medium text-foreground">
          {attachment.displayName}
        </div>
        <div className="flex min-w-0 items-center gap-1.5 text-caption text-muted-foreground">
          {attachmentVersion(attachment) > 1 && (
            <span
              className="shrink-0 rounded bg-muted px-1 font-medium"
              title={i18nT("Revision {value0} of this deliverable", {
                value0: attachmentVersion(attachment),
              })}
            >
              {i18nRich("v {value0}", {
                value0: attachmentVersion(attachment),
              })}
            </span>
          )}
          <span className="truncate">{attachmentSubtitle(attachment)}</span>
          {status === "uploading" && (
            <span
              className="h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-current border-r-transparent"
              aria-hidden
            />
          )}
          {failed && (
            <ShellAlertTriangleIcon
              className="h-3 w-3 shrink-0 text-destructive"
              aria-hidden
            />
          )}
        </div>
      </div>
      {href && (
        <a
          href={href}
          target={href.startsWith("blob:") ? "_blank" : undefined}
          rel={href.startsWith("blob:") ? "noreferrer" : undefined}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground opacity-70 hover:bg-muted hover:text-foreground group-hover/attachment:opacity-100"
          aria-label={i18nT("Open {value0}", {
            value0: attachment.displayName,
          })}
          title={i18nT("Open {value0}", { value0: attachment.displayName })}
          onClick={(event) => event.stopPropagation()}
        >
          <ShellExternalLinkIcon className="h-3.5 w-3.5" aria-hidden />
        </a>
      )}
      {onRemove && (
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onRemove();
          }}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground opacity-70 hover:bg-muted hover:text-foreground group-hover/attachment:opacity-100"
          aria-label={i18nT("Remove {value0}", {
            value0: attachment.displayName,
          })}
          title={i18nT("Remove {value0}", { value0: attachment.displayName })}
        >
          <ShellXIcon className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}

function AttachmentThumb({
  attachment,
  compact,
}: {
  attachment: ChatAttachmentView;
  compact: boolean;
}) {
  const sizeClass = compact ? "h-6 w-6" : "h-7 w-7";
  if (attachment.previewUrl && attachment.mimeType?.startsWith("image/")) {
    return (
      <img
        src={attachment.previewUrl}
        alt=""
        className={cn(sizeClass, "shrink-0 rounded object-cover")}
      />
    );
  }
  return (
    <span
      className={cn(
        sizeClass,
        "inline-flex shrink-0 items-center justify-center rounded bg-muted/70 text-muted-foreground",
      )}
      aria-hidden
    >
      {attachmentIcon(attachment)}
    </span>
  );
}

function attachmentIcon(attachment: ChatAttachmentView) {
  const name = attachment.displayName.toLowerCase();
  const mime = attachment.mimeType?.toLowerCase() ?? "";
  if (mime.startsWith("image/")) return <ShellPhotoIcon className="h-4 w-4" />;
  if (
    mime.includes("spreadsheet") ||
    mime.includes("excel") ||
    /\.(csv|tsv|xls|xlsx|xlsm)$/.test(name)
  ) {
    return <ShellFileSpreadsheetIcon className="h-4 w-4" />;
  }
  if (
    mime.includes("pdf") ||
    mime.includes("word") ||
    mime.startsWith("text/") ||
    /\.(pdf|doc|docx|txt|html|md)$/.test(name)
  ) {
    return <ShellFileTextIcon className="h-4 w-4" />;
  }
  return <ShellFileIcon className="h-4 w-4" />;
}

/** In-place revision counter from the attachment metadata; 0 when absent. */
function attachmentVersion(attachment: ChatAttachmentView): number {
  const version = attachment.asset?.metadata_json.version;
  return typeof version === "number" && Number.isFinite(version) ? version : 0;
}

function attachmentSubtitle(attachment: ChatAttachmentView): string {
  if (attachment.status === "uploading") return defineSourceText("Uploading");
  if (attachment.status === "pending") return defineSourceText("Ready to send");
  if (attachment.status === "error")
    return attachment.error || defineSourceText("Upload failed");
  const parts = [];
  const kind = attachment.asset?.asset_kind;
  if (kind) parts.push(kind.replace(/_/g, " "));
  const sizeBytes = attachment.sizeBytes;
  if (
    typeof sizeBytes === "number" &&
    Number.isFinite(sizeBytes) &&
    sizeBytes > 0
  ) {
    parts.push(formatBytes(sizeBytes));
  }
  const status = attachment.asset?.metadata_json.upload_status;
  if (typeof status === "string" && status) {
    // Deferred uploads return "pending": the document exists and a
    // background job is indexing it — show the processing treatment
    // instead of a raw status token.
    parts.push(status === "pending" ? "processing" : status);
  }
  return parts.join(" · ") || defineSourceText("Attached");
}

function assetHref(
  projectId: string | null,
  asset: AgentProjectAsset,
): string | null {
  if (!projectId) return null;
  try {
    return assetOpenPath(asset.asset_kind, projectId, asset.asset_id);
  } catch {
    return null;
  }
}
