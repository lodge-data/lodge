import { IconChevronRight, IconExternalLink } from "@tabler/icons-react";
import type { ReactNode } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { ENTITY_SUMMARY_RELATIONSHIP_LIMIT } from "./entityDetailPaths";
import { humanize, isOperationalFactKey, operationalFactLabel, formatOperationalFactValue, formatReferenceFactValue } from "./entityDetailFacts";

/** Rows the curated default shows, so the placeholder is the card's height. */
const SKELETON_FACT_ROWS = 3;

/**
 * The shape of what is coming, at the size it will be: three fact rows and
 * the connections block, which is what the curated default draws for almost
 * every entity. A card that opens small and grows as the read lands moves
 * under the cursor twice and re-clamps against the viewport each time; one
 * that opens at its final height only changes what the rows say.
 */
function NodeSummarySkeleton({ label }: { label: string }) {
  return (
    <div
      role="status"
      aria-label={label}
      data-testid="node-summary-skeleton"
      className="mt-2"
    >
      <div className="space-y-1">
        {Array.from({ length: SKELETON_FACT_ROWS }, (_, row) => (
          <div key={row} className="flex h-4 items-center justify-between gap-2">
            <Skeleton className="h-2.5 w-16" />
            <Skeleton className="h-2.5 w-24" />
          </div>
        ))}
      </div>
      <NodeSummaryConnectionsSkeleton />
    </div>
  );
}

/** The connections block while its own read is in flight. */
export function NodeSummaryConnectionsSkeleton() {
  return (
    <div
      className="mt-2 border-t border-border pt-2"
      data-testid="node-summary-relationships-skeleton"
    >
      <div className="mb-1 flex h-[15px] items-center">
        <Skeleton className="h-2 w-20" />
      </div>
      <div className="space-y-0.5">
        {Array.from({ length: ENTITY_SUMMARY_RELATIONSHIP_LIMIT }, (_, row) => (
          <div key={row} className="flex h-5 items-center gap-2 px-1">
            <Skeleton className="h-2.5 flex-1" />
            <Skeleton className="h-2 w-[40%]" />
          </div>
        ))}
      </div>
    </div>
  );
}

interface NodeSummaryBodyProps {
  contextRows?: string[];
  imageUrl: string | null;
  title: string;
  onImageError: () => void;
  showStats: boolean;
  counts: { degree: number | null; mentions: number | null; sources: number | null };
  facts: [string, unknown][];
  contextSummary: string;
  status: "loading" | "loaded" | "error";
  children: ReactNode;
}

export function NodeSummaryBody({ contextRows, imageUrl, title, onImageError, showStats, counts, facts, contextSummary, status, children }: NodeSummaryBodyProps) {
  const { t: i18nT } = useI18n();
  const { degree, mentions: mentionCount, sources: sourceCount } = counts;
  return (
      <div className="px-3 py-2">
        {contextRows && contextRows.length > 0 ? (
          <ul
            className="mb-2 space-y-0.5 text-caption text-foreground"
            data-testid="node-summary-context"
          >
            {contextRows.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        ) : null}
        {imageUrl ? (
          <img
            src={imageUrl}
            alt={title}
            onError={onImageError}
            className="mb-2 max-h-32 w-full rounded object-cover"
            data-testid="node-summary-image"
          />
        ) : null}
        {showStats ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption">
            {degree !== null ? (
              <span>
                <span className="font-medium text-foreground">{formatNumber(degree)}</span>{" "}
                <span className="text-muted-foreground">
                  {degree === 1 ? i18nT("connection") : i18nT("connections")}
                </span>
              </span>
            ) : null}
            {mentionCount !== null ? (
              <span>
                <span className="font-medium text-foreground">
                  {formatNumber(mentionCount)}
                </span>{" "}
                <span className="text-muted-foreground">
                  {mentionCount === 1 ? i18nT("mention") : i18nT("mentions")}
                </span>
              </span>
            ) : null}
            {sourceCount !== null ? (
              <span>
                <span className="font-medium text-foreground">
                  {formatNumber(sourceCount)}
                </span>{" "}
                <span className="text-muted-foreground">
                  {sourceCount === 1 ? i18nT("source") : i18nT("sources")}
                </span>
              </span>
            ) : null}
          </div>
        ) : null}

        {facts.length > 0 ? (
          <div className="mt-2 space-y-1">
            {facts.map(([key, value]) => (
              <div
                key={key}
                className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-baseline gap-2 text-caption"
              >
                <span className="min-w-0 capitalize text-muted-foreground">
                  {isOperationalFactKey(key)
                    ? operationalFactLabel(key)
                    : humanize(key)}
                </span>
                <span className="min-w-0 whitespace-pre-wrap text-right text-foreground">
                  {isOperationalFactKey(key)
                    ? formatOperationalFactValue(key, value)
                    : formatReferenceFactValue(key, value)}
                </span>
              </div>
            ))}
          </div>
        ) : null}

        {contextSummary ? (
          <p className="mt-2 whitespace-pre-wrap text-caption text-muted-foreground">
            {contextSummary}
          </p>
        ) : null}

        {children}

        {status === "loading" ? (
          <NodeSummarySkeleton label={i18nT("Loading properties…")} />
        ) : null}
        {status === "error" ? (
          <div className="mt-2 text-caption text-muted-foreground">
            {i18nT("Properties unavailable")}
          </div>
        ) : null}
      </div>
  );
}

/** One footer row: a link that leaves the pane, or an action the card runs. */
export interface CardLinkRow {
  label: string;
  href: string | null;
  onClick: (() => void) | null;
  /** Drawn with the outward arrow: the action opens something elsewhere. */
  external?: boolean;
}
export function NodeSummaryLinks({ links, onOpenDetails }: { links: CardLinkRow[]; onOpenDetails?: () => void }) {
  const { t: i18nT } = useI18n();
  return <>
      {links.map((link) =>
        link.href !== null ? (
          <a
            key={link.href ?? link.label}
            href={link.href}
            target="_blank"
            rel="noreferrer noopener"
            data-testid="node-summary-link"
            className="flex w-full items-center justify-between border-t border-border px-3 py-1.5 text-xs text-foreground hover:bg-surface-hover"
          >
            <span className="min-w-0 whitespace-pre-wrap text-left">{link.label}</span>
            <IconExternalLink className="size-3.5 shrink-0 text-muted-foreground" />
          </a>
        ) : (
          <button
            key={link.href ?? link.label}
            type="button"
            data-testid="node-summary-link"
            onClick={() => link.onClick?.()}
            className="flex w-full items-center justify-between border-t border-border px-3 py-1.5 text-xs text-foreground hover:bg-surface-hover"
          >
            <span className="min-w-0 whitespace-pre-wrap text-left">{link.label}</span>
            {link.external ? (
              <IconExternalLink className="size-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <IconChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
            )}
          </button>
        ),
      )}
      {onOpenDetails ? (
        <button
          type="button"
          data-testid="node-summary-open-details"
          onClick={onOpenDetails}
          className="flex w-full items-center justify-between border-t border-border px-3 py-1.5 text-xs text-foreground hover:bg-surface-hover"
        >
          <span>{i18nT("Open details")}</span>
          <IconChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
        </button>
      ) : null}
  </>;
}
