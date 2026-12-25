import { useState } from "react";
import type { EntitySourceListing } from "@/modules/network-analysis/types";
import { visibleEntitySources } from "./entitySourcesListModel";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function EntitySourcesList({
  sources,
}: {
  sources: EntitySourceListing[];
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const visibleSources = visibleEntitySources(sources, expanded);
  const hiddenCount = sources.length - visibleSources.length;
  return (
    <div className="grid max-h-72 gap-2 overflow-y-auto pr-1">
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Source assets attached to this entity or used to extract its facts. Merged duplicates contribute their sources too. {value0}",
          { value0: " " },
        )}{" "}
        {sources.length > 0 ? (
          <>
            {" "}
            {i18nT("Showing")}
            {visibleSources.length.toLocaleString(getActiveLocale())}{" "}
            {i18nT("of")} {sources.length.toLocaleString(getActiveLocale())}{" "}
            {i18nT("sources.")}
          </>
        ) : null}
      </p>
      {visibleSources.map((source) => {
        const linkUrl =
          source.url && isSafeHttpUrl(source.url) ? source.url : null;
        const sourceId =
          source.asset_id ||
          source.document_id ||
          source.source_link_id ||
          "Source";
        const label = source.title || linkUrl || sourceId;
        const locatorLabel = formatLocator(source.locator);
        const row = (
          <div className="min-w-0 rounded-md border border-border bg-background p-2 transition-colors hover:border-foreground/30 hover:bg-surface-hover">
            <div className="truncate text-sm font-medium" title={label}>
              {label}
            </div>
            {linkUrl ? (
              <div
                className="truncate text-xs text-muted-foreground"
                title={linkUrl}
              >
                {linkUrl}
              </div>
            ) : null}
            <div className="mt-1 flex min-w-0 gap-2 text-caption text-muted-foreground">
              <span>{source.asset_kind || i18nT("document")}</span>
              {locatorLabel ? (
                <span className="truncate">{locatorLabel}</span>
              ) : null}
              {source.association === "attached" ? (
                <span>{i18nT("attached")}</span>
              ) : null}
            </div>
          </div>
        );
        return linkUrl ? (
          <a
            key={
              source.source_link_id ||
              `${source.asset_kind || "document"}:${sourceId}`
            }
            href={linkUrl}
            target="_blank"
            rel="noreferrer"
            className="block min-w-0"
          >
            {row}
          </a>
        ) : (
          <div
            key={
              source.source_link_id ||
              `${source.asset_kind || "document"}:${sourceId}`
            }
            className="min-w-0"
          >
            {row}
          </div>
        );
      })}
      {hiddenCount > 0 || expanded ? (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="h-8 rounded-md border border-border bg-background px-2 text-xs font-medium hover:bg-surface-hover"
          aria-expanded={expanded}
        >
          {expanded ? i18nT("Preview") : i18nT("Show all")}
        </button>
      ) : null}
    </div>
  );
}

function formatLocator(
  locator?: Record<string, unknown> | null,
): string | null {
  if (!locator) return null;
  if (typeof locator.row_key === "string") return `row ${locator.row_key}`;
  if (Array.isArray(locator.row_ids)) return `${locator.row_ids.length} rows`;
  if (Array.isArray(locator.row_range) && locator.row_range.length === 2) {
    return `rows ${String(locator.row_range[0])}–${String(locator.row_range[1])}`;
  }
  if (typeof locator.chunk_index === "number")
    return `chunk ${locator.chunk_index}`;
  if (typeof locator.page_number === "number")
    return `page ${locator.page_number}`;
  if (locator.identity && typeof locator.identity === "object") {
    return Object.entries(locator.identity as Record<string, unknown>)
      .slice(0, 2)
      .map(([key, value]) => `${key}: ${String(value)}`)
      .join(" · ");
  }
  return "specific source section";
}

function isSafeHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}
