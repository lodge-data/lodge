import { useMemo, useState } from "react";

import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterChip } from "@/components/ui/chip";
import { SearchField } from "@/components/ui/search-field";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import type { AppTemplate, AppTemplateCategory } from "./api";
import { LoadFailure } from "./LoadFailure";
import { categoriesIn, CATEGORY_LABELS, filterTemplates } from "./storeCatalog";
import { TemplateCardGrid } from "./TemplateCard";

/** The catalog while it loads, or why it could not. */
export function CatalogLoading({
  error,
  onRetry,
}: {
  error: string | null;
  onRetry: () => void;
}) {
  const { t: i18nT } = useI18n();
  return error !== null ? (
    <LoadFailure
      message={i18nT("App templates could not be loaded: {value0}", {
        value0: error,
      })}
      onRetry={onRetry}
    />
  ) : (
    <SkeletonRows label={i18nT("Loading app templates")} count={3} />
  );
}

/**
 * The app store: every template this project can install, as store cards,
 * with a search and a category filter. Picking a card opens its listing.
 * Shared by the App store page and the New menu's install walkthrough.
 */
export function TemplateStore({
  projectId,
  templates,
  error,
  onRetry,
  onPick,
  gridClassName,
}: {
  projectId: string;
  /** ``null`` while the catalog loads. */
  templates: AppTemplate[] | null;
  error: string | null;
  onRetry: () => void;
  onPick: (template: AppTemplate) => void;
  /** Bounds the card grid, which scrolls inside it. */
  gridClassName?: string;
}) {
  const { t: i18nT } = useI18n();
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<AppTemplateCategory | null>(null);
  const categories = useMemo(() => categoriesIn(templates ?? []), [templates]);
  const shown = useMemo(
    () => filterTemplates(templates ?? [], query, category),
    [templates, query, category],
  );

  if (error !== null || templates === null) {
    return <CatalogLoading error={error} onRetry={onRetry} />;
  }
  if (templates.length === 0) {
    return (
      <EmptyState
        title={i18nT("No app templates yet")}
        description={i18nT(
          "A project shows up here once someone publishes it as an app template from its home page.",
        )}
      />
    );
  }
  return (
    <div className="flex min-h-0 min-w-0 flex-col gap-3">
      <div
        role="search"
        className="flex min-w-0 flex-wrap items-center gap-2"
      >
        <SearchField
          label={i18nT("Search apps")}
          placeholder={i18nT("Search apps")}
          value={query}
          onValueChange={setQuery}
          density="compact"
          className="w-full max-w-72 min-w-40 flex-1"
        />
        {categories.length > 0 ? (
          <FilterChip
            label={i18nT("Category")}
            value={category ? i18nT(CATEGORY_LABELS[category]) : null}
            onClear={() => setCategory(null)}
            density="compact"
          >
            {categories.map((option) => (
              <DropdownMenuItem
                key={option}
                onSelect={() => setCategory(option)}
              >
                {i18nT(CATEGORY_LABELS[option])}
              </DropdownMenuItem>
            ))}
          </FilterChip>
        ) : null}
      </div>
      {shown.length === 0 ? (
        <EmptyState
          title={i18nT("No apps match")}
          description={i18nT("Try other words or another category.")}
        />
      ) : (
        <TemplateCardGrid
          projectId={projectId}
          templates={shown}
          onPick={onPick}
          className={cn("min-h-0 overflow-y-auto", gridClassName)}
        />
      )}
    </div>
  );
}
