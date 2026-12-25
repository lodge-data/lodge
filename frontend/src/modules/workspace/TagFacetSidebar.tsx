import { IconTag } from "@tabler/icons-react";
import { cn } from "@/lib/utils";
import type { TagFacet } from "./api";
import { useI18n } from "@/lib/i18n";

interface TagFacetSidebarProps {
  facets: TagFacet[];
  selected: string[];
  onToggle: (label: string) => void;
}

export function TagFacetSidebar({
  facets,
  selected,
  onToggle,
}: TagFacetSidebarProps) {
  const { t: i18nT } = useI18n();
  return (
    <aside
      className="border-border bg-background/40 hidden w-56 shrink-0 flex-col overflow-hidden border-r md:flex"
      data-testid="tag-facet-sidebar"
    >
      <header className="text-muted-foreground flex items-center gap-1.5 px-4 py-3 text-caption font-semibold uppercase tracking-wide">
        <IconTag className="h-3.5 w-3.5" />
        {i18nT("Tags")}
      </header>
      <ul className="flex-1 overflow-y-auto px-2 pb-3">
        {facets.length === 0 ? (
          <li className="text-muted-foreground px-2 py-1 text-xs italic">
            {i18nT("No tags in this scope.")}
          </li>
        ) : (
          facets.map((facet) => {
            const active = selected.includes(facet.label);
            return (
              <li key={facet.label}>
                <button
                  type="button"
                  onClick={() => onToggle(facet.label)}
                  data-testid={`tag-facet-${facet.label}`}
                  data-active={active}
                  className={cn(
                    "group flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left text-xs transition-colors",
                    active
                      ? "bg-surface-active font-medium text-foreground"
                      : "text-foreground/80 hover:bg-surface-hover",
                  )}
                >
                  <span className="truncate font-medium">{facet.label}</span>
                  <span
                    className={cn(
                      "text-caption tabular-nums",
                      active ? "text-primary/80" : "text-muted-foreground",
                    )}
                  >
                    {facet.count}
                  </span>
                </button>
              </li>
            );
          })
        )}
      </ul>
    </aside>
  );
}
