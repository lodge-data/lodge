import { createElement, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { entityTypeMarkIcon } from "@/modules/admin/entityTypes/entityTypeMarkIcon";
import type { AssetDescriptor } from "./api";
import { getAssetKindMeta } from "./assetKindMeta";
import { formatSize } from "./format";
import { PythonLogo, SqlLogo } from "./runtimeLogos";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface AssetThumbnailProps {
  asset: AssetDescriptor;
  /** Tailwind size + radius. ``"sm"`` is the dense list-row badge,
   * ``"lg"`` is the grid card header. */
  size: "sm" | "lg";
  className?: string;
}

/** Workspace thumbnail.
 *
 * This component only renders data the server actually loaded for the
 * asset. It intentionally avoids screenshot-looking guesses for files
 * whose real rendered surface is not available in the workspace index
 * yet, especially DOCX/PDF document workspaces.
 */
export function AssetThumbnail({
  asset,
  size,
  className,
}: AssetThumbnailProps) {
  const sizeCls =
    size === "sm" ? "h-11 w-11 rounded-md" : "h-full w-full rounded-md";

  if (size === "sm") {
    return (
      <div
        className={cn(
          "relative flex shrink-0 items-center justify-center overflow-visible text-muted-foreground",
          sizeCls,
          className,
        )}
        data-testid="asset-thumbnail"
        data-kind={asset.kind}
      >
        {renderAssetIcon(asset, "h-7 w-7")}
      </div>
    );
  }

  return (
    <div
      className={cn(
        "bg-muted/25 text-muted-foreground relative flex shrink-0 overflow-hidden border border-border/70",
        sizeCls,
        className,
      )}
      data-testid="asset-thumbnail"
      data-kind={asset.kind}
    >
      <LargeThumbnail asset={asset} />
    </div>
  );
}

function LargeThumbnail({ asset }: { asset: AssetDescriptor }) {
  switch (asset.kind) {
    case "document":
      return <DocumentThumbnail asset={asset} />;
    case "document_workspace":
      return (
        <UnavailableThumbnail
          asset={asset}
          label={defineSourceText("Document surface")}
          detail={asset.thumbnail?.content_format?.toUpperCase() || defineSourceText("Document")}
          description={defineSourceText("Open to view the live rendered document.")}
        />
      );
    case "datatable":
    case "spreadsheet_workspace":
      return <TableThumbnail asset={asset} />;
    case "transform":
      return <SourceThumbnail asset={asset} />;
    default:
      return <MetadataThumbnail asset={asset} />;
  }
}

function DocumentThumbnail({ asset }: { asset: AssetDescriptor }) {
  const mimeType = asset.thumbnail?.mime_type ?? "";
  const lines = textLines(asset.thumbnail?.preview_text, 5);
  const canRenderText = mimeType ? isTextLikeMime(mimeType) : lines.length > 0;
  if (!canRenderText || lines.length === 0) {
    return (
      <UnavailableThumbnail
        asset={asset}
        label={defineSourceText("No text thumbnail")}
        detail={mimeType || defineSourceText("Document")}
        description={defineSourceText("Open the document to view its contents.")}
      />
    );
  }
  return (
    <PreviewFrame
      asset={asset}
      label={mimeTypeLabel(mimeType)}
      body={
        <div className="space-y-1.5">
          {lines.map((line, index) => (
            <p
              key={`${index}-${line}`}
              className="line-clamp-1 text-caption leading-4 text-foreground/85"
            >
              {line}
            </p>
          ))}
        </div>
      }
    />
  );
}

function TableThumbnail({ asset }: { asset: AssetDescriptor }) {
  const columns = (asset.thumbnail?.columns ?? []).slice(0, 6);
  if (columns.length === 0) {
    return (
      <UnavailableThumbnail
        asset={asset}
        label={defineSourceText("No schema thumbnail")}
        detail={defineSourceText("Schema not indexed")}
        description={defineSourceText("Open the table to inspect its columns.")}
      />
    );
  }
  return (
    <PreviewFrame
      asset={asset}
      label={
        asset.size_metric !== null
          ? formatSize(asset.kind, asset.size_metric)
          : defineSourceText("Table")
      }
      body={
        <div className="overflow-hidden rounded border border-border/70 bg-background/65">
          <div className="grid grid-cols-2 border-b border-border/70 bg-muted/40">
            {columns.slice(0, 2).map((column) => (
              <div
                key={column}
                className="truncate border-r border-border/60 px-2 py-1 text-caption font-medium text-foreground/80 last:border-r-0"
              >
                {column}
              </div>
            ))}
          </div>
          <div className="grid grid-cols-2">
            {columns.slice(2).map((column) => (
              <div
                key={column}
                className="truncate border-r border-t border-border/50 px-2 py-1 text-caption text-muted-foreground odd:border-r"
              >
                {column}
              </div>
            ))}
          </div>
        </div>
      }
    />
  );
}

function SourceThumbnail({ asset }: { asset: AssetDescriptor }) {
  const lines = sourceLines(asset.thumbnail?.source_code, 7);
  const runtime = transformRuntimeLabel(asset.thumbnail?.content_format);
  if (lines.length === 0) {
    return (
      <UnavailableThumbnail
        asset={asset}
        label={defineSourceText("No source thumbnail")}
        detail={defineSourceText("Source not indexed")}
        description={defineSourceText("Open the transform to inspect its source.")}
      />
    );
  }
  return (
    <PreviewFrame
      asset={asset}
      label={defineSourceText("{value0} source", { value0: runtime })}
      body={
        <pre className="max-h-full overflow-hidden rounded border border-border/70 bg-background/75 p-2 font-mono text-caption leading-4 text-foreground/80">
          {lines.map((line, index) => (
            <span key={`${index}-${line}`} className="block truncate">
              {line || " "}
            </span>
          ))}
        </pre>
      }
    />
  );
}

function transformRuntimeLabel(runtime: string | null | undefined): string {
  const normalized = runtime?.toLowerCase();
  if (normalized === "python") return defineSourceText("Python");
  return defineSourceText("SQL");
}

function MetadataThumbnail({ asset }: { asset: AssetDescriptor }) {
  const { t: i18nT } = useI18n();
  const meta = getAssetKindMeta(asset.kind);
  const details = [
    i18nT(meta.displayName),
    asset.size_metric !== null && asset.size_metric !== undefined
      ? formatSize(
          asset.kind,
          asset.size_metric,
          asset.thumbnail?.processing_status,
        )
      : null,
    asset.thumbnail?.source_type
      ? `Source: ${asset.thumbnail.source_type}`
      : null,
  ].filter(Boolean);
  return (
    <PreviewFrame
      asset={asset}
      label={defineSourceText("Asset")}
      body={
        <div className="flex h-full items-center gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded border border-border/70 bg-background/65">
            {renderAssetIcon(asset, "h-5 w-5 text-muted-foreground")}
          </div>
          <div className="min-w-0 space-y-1">
            {details.map((detail) => (
              <div
                key={detail}
                className="truncate text-caption leading-4 text-foreground/80"
              >
                {detail}
              </div>
            ))}
          </div>
        </div>
      }
    />
  );
}

function UnavailableThumbnail({
  asset,
  label,
  detail,
  description,
}: {
  asset: AssetDescriptor;
  label: string;
  detail: string;
  description: string;
}) {
  return (
    <PreviewFrame
      asset={asset}
      label={label}
      body={
        <div className="flex h-full items-center gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded border border-border/70 bg-background/65">
            {renderAssetIcon(asset, "h-5 w-5 text-muted-foreground")}
          </div>
          <div className="min-w-0">
            <div className="truncate text-caption font-medium text-foreground/80">
              {detail}
            </div>
            <div className="mt-1 line-clamp-2 text-caption leading-3 text-muted-foreground">
              {description}
            </div>
          </div>
        </div>
      }
    />
  );
}

function renderAssetIcon(asset: AssetDescriptor, className: string): ReactNode {
  if (asset.avatar_url) {
    // The asset's own picture stands in for the kind mark wherever the mark
    // would have been drawn.
    return (
      <img
        src={asset.avatar_url}
        alt=""
        loading="lazy"
        decoding="async"
        className={`${className} rounded-[3px] border border-border object-cover`}
      />
    );
  }
  if (asset.kind === "entity") {
    return createElement(
      entityTypeMarkIcon(asset.entity_type_icon, asset.entity_type_color),
      { className },
    );
  }
  if (asset.kind !== "transform") {
    return createElement(getAssetKindMeta(asset.kind).Icon, {
      className,
      "aria-hidden": true,
    });
  }

  const runtime = asset.thumbnail?.content_format?.toLowerCase();
  if (runtime === "python") {
    return <PythonLogo className={className} aria-hidden />;
  }
  return <SqlLogo className={className} aria-hidden />;
}

function PreviewFrame({
  asset,
  label,
  body,
}: {
  asset: AssetDescriptor;
  label: string;
  body: ReactNode;
}) {
  return (
    <div className="flex h-full w-full flex-col bg-card/80">
      <div className="flex items-center justify-between gap-2 border-b border-border/70 bg-muted/30 px-3 py-2">
        <span className="truncate text-caption font-medium text-muted-foreground">
          {label}
        </span>
        <span className="truncate text-caption text-muted-foreground/80">
          {new Date(asset.updated_at).toLocaleDateString(getActiveLocale())}
        </span>
      </div>
      <div className="min-h-0 flex-1 p-3">{body}</div>
    </div>
  );
}

function isTextLikeMime(mimeType: string): boolean {
  const normalized = mimeType.toLowerCase();
  return (
    normalized.startsWith("text/") ||
    normalized.includes("json") ||
    normalized.includes("xml") ||
    normalized.includes("markdown")
  );
}

function mimeTypeLabel(mimeType: string): string {
  if (!mimeType) return defineSourceText("Text");
  if (mimeType === "text/plain") return defineSourceText("Text");
  return mimeType;
}

function textLines(
  value: string | null | undefined,
  maxLines: number,
): string[] {
  if (!value) return [];
  return value
    .split(/\s*\n+\s*|(?<=\.)\s+/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, maxLines);
}

function sourceLines(
  value: string | null | undefined,
  maxLines: number,
): string[] {
  if (!value) return [];
  return value
    .split("\n")
    .map((line) => line.trimEnd())
    .filter((line, index, lines) => line.trim() || index < lines.length - 1)
    .slice(0, maxLines);
}
