import { IconAlertTriangle } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

import type { EntityFact, PropertySource } from "./entityFactsModel";

/** The compact chips at the end of a fact row: how many values it holds and
 *  where they came from, plus the source list shown when the row opens. */
export function ValuesMarker({
  count,
  conflict,
  open,
  onClick,
}: {
  count: number;
  conflict: boolean;
  open: boolean;
  onClick: () => void;
}) {
  const { t: i18nT } = useI18n();
  const label = i18nT("{count} values", { count: count.toLocaleString(getActiveLocale()) });
  const button = (
    <button
      type="button"
      aria-expanded={open}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-0.5 rounded border px-1.5 text-caption leading-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        conflict
          ? "border-amber-500/40 bg-amber-500/10 text-amber-700 hover:bg-amber-500/20 dark:text-amber-400"
          : "border-border text-muted-foreground hover:bg-muted hover:text-foreground",
      )}
    >
      {conflict ? <IconAlertTriangle className="size-3" aria-hidden /> : null}
      {label}
    </button>
  );
  if (!conflict) return button;
  return (
    <LightweightTooltip
      label={i18nT("Sources disagree on this value. Open it to compare their evidence.")}
    >
      {button}
    </LightweightTooltip>
  );
}

export function SourceChip({
  fact,
  loading,
  onClick,
}: {
  fact: EntityFact;
  loading: boolean;
  onClick: () => void;
}) {
  const { t: i18nT } = useI18n();
  const kinds = fact.provenance?.source_kinds ?? fact.claim?.source_kinds ?? [];
  if (fact.sources.length === 0 && kinds.length === 0) {
    return loading ? (
      <span className="h-4 w-16 animate-pulse rounded bg-muted" aria-hidden />
    ) : null;
  }
  const names =
    fact.sources.length > 0
      ? fact.sources.map((source) => sourceLabel(source, i18nT))
      : kinds.map((kind) => i18nT(getAssetKindMeta(kind).displayName));
  const extra = names.length - 1;
  return (
    <LightweightTooltip label={names.join(", ")}>
      <button
        type="button"
        onClick={onClick}
        aria-label={i18nT("Sources: {names}", { names: names.join(", ") })}
        className="inline-flex max-w-[11rem] items-center gap-1 rounded border border-border bg-background px-1.5 text-caption leading-4 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <span className="min-w-0 truncate">{names[0]}</span>
        {extra > 0 ? <span className="shrink-0">+{extra}</span> : null}
      </button>
    </LightweightTooltip>
  );
}

export function SourceList({
  projectId,
  sources,
}: {
  projectId: string | undefined;
  sources: PropertySource[];
}) {
  const { t: i18nT } = useI18n();
  return (
    <ul className="flex min-w-0 flex-wrap gap-1.5" aria-label={i18nT("Sources")}>
      {sources.map((source) => {
        const meta = getAssetKindMeta(source.kind);
        const label = sourceLabel(source, i18nT);
        return (
          <li key={`${source.kind}:${source.id}`} className="min-w-0">
            {projectId ? (
              <Link
                to={meta.detailPath(projectId, source.id)}
                className="inline-flex min-w-0 items-center gap-1 rounded border border-border bg-background px-1.5 py-0.5 text-caption text-primary underline-offset-2 hover:underline"
              >
                <span className="break-words">{label}</span>
              </Link>
            ) : (
              <span className="break-words">{label}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function sourceLabel(
  source: PropertySource,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  return source.name ?? i18nT(getAssetKindMeta(source.kind).displayName);
}
