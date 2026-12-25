import { Link } from "react-router-dom";

import type { EntityFacetMap as EntityFacetMapData } from "@/modules/network-analysis/types";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { useI18n, getActiveLocale } from "@/lib/i18n";

export function EntityFacetMap({
  projectId,
  facetMap,
}: {
  projectId: string | undefined;
  facetMap: EntityFacetMapData;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const EntityLogo = ASSET_KIND_LOGOS.entity;
  if (facetMap.total_facets === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("No specialized facets have been accepted for this entity yet.")}
      </p>
    );
  }
  return (
    <div className="grid max-h-96 gap-3 overflow-y-auto pr-1">
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Specialized entities stay separate and clickable while rolling up under this broader entity. {value0} {value1}",
          {
            value0: " ",
            value1: facetMap.truncated
              ? i18nT(" This view is capped; inspect the graph for all facets.")
              : "",
          },
        )}
      </p>
      {facetMap.groups.map((group) => (
        <section key={group.key} className="grid gap-2">
          <div className="flex min-w-0 items-center justify-between gap-2">
            <h3 className="truncate text-xs font-semibold text-muted-foreground">
              {group.label}
            </h3>
            <span className="shrink-0 text-xs text-muted-foreground">
              {group.count.toLocaleString(getActiveLocale())}
            </span>
          </div>
          {group.facets.map((facet) => {
            const href = projectId
              ? `/projects/${projectId}/entities/${facet.entity_id}`
              : null;
            const row = (
              <div className="flex min-w-0 items-center gap-2 rounded-md border border-border bg-background p-2 transition-colors hover:border-foreground/30 hover:bg-surface-hover">
                <span className="flex size-7 shrink-0 items-center justify-center rounded-md border border-border bg-background">
                  <EntityLogo className="h-4 w-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">
                    {facet.canonical_name}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {i18nRich("{value0} · depth {value1}", {
                      value0: facet.entity_type,
                      value1: facet.depth,
                    })}
                  </span>
                </span>
              </div>
            );
            return href ? (
              <Link
                key={facet.relationship_id}
                to={href}
                className="block min-w-0"
              >
                {row}
              </Link>
            ) : (
              <div key={facet.relationship_id} className="min-w-0">
                {row}
              </div>
            );
          })}
        </section>
      ))}
    </div>
  );
}
