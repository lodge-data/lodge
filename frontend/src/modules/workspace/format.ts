import { formatRelativeTime } from "@/lib/i18n/format";

import type { AssetDescriptor } from "./api";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

/** Asset rows render "X ago" up to 30 days, then absolute date —
 * the cutoff keeps stale assets from displaying as "37 days ago"
 * which is harder to scan than a real date. */
export function formatRelative(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const ageDays = (Date.now() - date.getTime()) / (24 * 60 * 60 * 1000);
  if (ageDays >= 30) return date.toLocaleDateString(getActiveLocale());
  return formatRelativeTime(date);
}

/** Kind-aware "size" formatter. Each kind labels its size_metric with
 * the appropriate noun (mentions / rows / chunks); other kinds just
 * render the raw count. */
export function formatSize(
  kind: AssetDescriptor["kind"],
  size: number,
  processingStatus?: string | null,
): string {
  if (kind === "document" && size === 0) {
    switch (processingStatus) {
      case "pending":
      case "processing":
      case "extracting":
        return "Extracting";
      case "pending_embedding":
        return "Indexing";
      case "failed":
        return "Extraction failed";
      case "skipped_permanent":
        return "Skipped";
    }
  }
  switch (kind) {
    case "entity":
      return `${size.toLocaleString(getActiveLocale())} mentions`;
    case "datatable":
      return `${size.toLocaleString(getActiveLocale())} rows`;
    case "document":
      return `${size.toLocaleString(getActiveLocale())} chunks`;
    default:
      return size.toLocaleString(getActiveLocale());
  }
}

/** Stable cache key for an asset across selection sets, focus tracking,
 * and de-duplication during paginated merges. ``kind`` alone isn't
 * unique (two kinds can share an id space) and ``id`` alone isn't
 * unique across the union. */
export function selectionKey(asset: AssetDescriptor): string {
  return `${asset.kind}:${asset.id}`;
}

/** Display label for an asset reference. Prefers the resolved name
 * (``Document.title``, ``Entity.canonical_name``, ...) and falls back
 * to a kind label when the server hasn't or can't resolve one
 * (hard-deleted asset, cross-project redaction, ``name_column`` is
 * null). Shared between lineage rows, graph nodes, and trace evidence
 * so the placeholder format stays consistent without exposing raw ids. */
export function formatAssetLabel(
  name: string | null | undefined,
  kind: AssetDescriptor["kind"],
  id: string,
): string {
  void id;
  return name ?? defineSourceText("Unnamed {value0}", { value0: kind.replace(/_/g, " ") });
}
