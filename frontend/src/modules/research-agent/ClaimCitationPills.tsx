import { IconListSearch } from "@tabler/icons-react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import type { CitedSourceRef, ClaimCitation } from "@/hooks/useResearchStream";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { AssetLocatorPayload } from "@/modules/workspace/assetLocators";
import { defineSourceText, useI18n } from "@/lib/i18n";

function sourceKey(source: CitedSourceRef): string {
  return JSON.stringify({
    kind: source.kind,
    id: source.id,
    locator: source.locator ?? null,
  });
}

function sourceHref(projectId: string, source: CitedSourceRef): string {
  const meta = getAssetKindMeta(source.kind);
  const pathBuilder = meta.locationPath ?? meta.detailPath;
  return pathBuilder(
    projectId,
    source.id,
    (source.locator ?? undefined) as AssetLocatorPayload | undefined,
  );
}

function sourceLabel(
  source: CitedSourceRef,
  translate: ReturnType<typeof useI18n>["t"],
): string {
  const meta = getAssetKindMeta(source.kind);
  return (
    source.label || `${translate(meta.displayName)} ${source.id.slice(0, 8)}`
  );
}

function dedupeSources(sources: CitedSourceRef[]): CitedSourceRef[] {
  const seen = new Set<string>();
  const out: CitedSourceRef[] = [];
  for (const source of sources) {
    const key = sourceKey(source);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(source);
  }
  return out;
}

/** Deduplicated cited-source pills under an assistant message: one pill
 * per (kind, id, locator), tinted and logo-marked by asset kind so a
 * document, its workspace, an entity, and a table read apart at a
 * glance. When the run consulted more sources than the answer cites,
 * a "View all" dialog lists every source with its full, untruncated title. */
export function ClaimCitationPills({
  claims,
  allSources,
  projectId,
}: {
  claims: ClaimCitation[];
  allSources?: CitedSourceRef[];
  projectId: string | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!claims.length || !projectId) return null;
  const citedSources = Array.from(
    claims
      .reduce(
        (acc, claim, claimIndex) => {
          for (const source of claim.sources) {
            const key = sourceKey(source);
            const existing = acc.get(key);
            if (existing) {
              existing.claimNumbers.add(claimIndex + 1);
            } else {
              acc.set(key, {
                source,
                claimNumbers: new Set([claimIndex + 1]),
              });
            }
          }
          return acc;
        },
        new Map<
          string,
          {
            source: ClaimCitation["sources"][number];
            claimNumbers: Set<number>;
          }
        >(),
      )
      .values(),
  );

  const everySource = dedupeSources(allSources ?? []);
  // Offer "view all" only when the run drew on more sources than the answer
  // cited inline -- otherwise the pills already show everything.
  const showViewAll = everySource.length > citedSources.length;

  return (
    <div className="not-prose mt-2 flex flex-wrap items-center gap-1.5">
      {citedSources.map(({ source, claimNumbers }, sourceIndex) => {
        const meta = getAssetKindMeta(source.kind);
        const href = sourceHref(projectId, source);
        const label = sourceLabel(source, i18nT);
        const claimLabel =
          claimNumbers.size > 6
            ? defineSourceText("{value0} claims", { value0: claimNumbers.size })
            : defineSourceText(
                "{count, plural, one {claim} other {claims}} {claimNumbers}",
                {
                  count: claimNumbers.size,
                  claimNumbers: Array.from(claimNumbers).join(", "),
                },
              );
        const KindIcon = meta.Icon;
        return (
          <a
            key={sourceKey(source)}
            href={href}
            title={i18nT("{value0} — {value1}, cited by {value2}", {
              value0: label,
              value1: i18nT(meta.displayName),
              value2: claimLabel,
            })}
            className={`${meta.badgeClass} inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-medium no-underline transition hover:brightness-125 focus:outline-none focus-visible:ring-2`}
          >
            <KindIcon size={13} className="shrink-0" aria-hidden />
            <span className="tabular-nums opacity-60">{sourceIndex + 1}</span>
            <span className="max-w-48 truncate">{label}</span>
          </a>
        );
      })}

      {showViewAll && (
        <Dialog>
          <DialogTrigger asChild>
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded border border-dashed border-border px-1.5 py-0.5 text-caption font-medium text-muted-foreground transition hover:border-solid hover:text-foreground focus:outline-none focus-visible:ring-2"
            >
              <IconListSearch size={13} className="shrink-0" aria-hidden />
              {i18nRich("View all {value0} sources", {
                value0: everySource.length,
              })}
            </button>
          </DialogTrigger>
          <DialogContent className="max-w-lg">
            <DialogHeader>
              <DialogTitle>
                {i18nT("Sources ( {value0} )", { value0: everySource.length })}
              </DialogTitle>
            </DialogHeader>
            <div className="-mx-2 max-h-[60vh] overflow-y-auto">
              {everySource.map((source, index) => {
                const meta = getAssetKindMeta(source.kind);
                const KindIcon = meta.Icon;
                return (
                  <a
                    key={sourceKey(source)}
                    href={sourceHref(projectId, source)}
                    className="flex items-start gap-2 rounded px-2 py-1.5 no-underline hover:bg-muted"
                  >
                    <KindIcon
                      size={15}
                      className="mt-0.5 shrink-0 text-muted-foreground"
                      aria-hidden
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block break-words text-sm text-foreground">
                        {sourceLabel(source, i18nT)}
                      </span>
                      <span className="text-caption text-muted-foreground">
                        {i18nT(meta.displayName)}
                      </span>
                    </span>
                    <span className="shrink-0 text-caption tabular-nums text-muted-foreground/60">
                      {index + 1}
                    </span>
                  </a>
                );
              })}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
