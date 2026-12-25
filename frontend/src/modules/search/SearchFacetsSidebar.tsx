import { IconX } from "@tabler/icons-react";
import type { AssetSearchFacetBucket } from "./api";
import {
  clearFacet,
  FACET_FIELD_FOR_KEY,
  toggleFacetValue,
  type FacetKey,
  type SearchFilters,
} from "./searchFilters";
import { getSearchAssetKindMeta } from "./searchAssetMeta";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

interface SearchFacetsSidebarProps {
  facets: Record<string, AssetSearchFacetBucket[]>;
  filters: SearchFilters;
  onFiltersChange: (next: SearchFilters) => void;
  /** Optional map of id → display name for project/owner buckets.
   * When absent, the raw UUID is shown truncated. Callers that
   * have hydrated user/project names pass them through so the
   * sidebar renders human-friendly labels. */
  projectNames?: Record<string, string>;
  ownerNames?: Record<string, string>;
}

interface FacetSectionConfig {
  key: FacetKey;
  title: LocalizedText;
  renderLabel: (value: string) => LocalizedText;
}

/** Per-section config. Kind labels resolve to the friendly display
 * name via ASSET_KIND_META so the sidebar matches the cmd-K palette
 * + asset row badge conventions. */
function buildSections(
  projectNames: Record<string, string> | undefined,
  ownerNames: Record<string, string> | undefined,
): FacetSectionConfig[] {
  const truncateId = (value: string) =>
    value.length > 10 ? `${value.slice(0, 8)}…` : value;
  return [
    {
      key: "kinds",
      title: defineText("Kind"),
      renderLabel: (value) => getSearchAssetKindMeta(value).displayName,
    },
    {
      key: "tags",
      title: defineText("Tags"),
      renderLabel: (value) => value,
    },
    {
      key: "glossaryTerms",
      title: defineText("Glossary terms"),
      renderLabel: (value) => value,
    },
    {
      key: "qualityStatuses",
      title: defineText("Quality"),
      renderLabel: (value) =>
        ({
          pass: "Passing",
          fail: "Failing",
          error: defineSourceText("Errored"),
          not_run: "Not run",
          no_rules: "No rules",
        })[value] ?? value,
    },
    {
      key: "projectIds",
      title: defineText("Project"),
      renderLabel: (value) => projectNames?.[value] ?? truncateId(value),
    },
    {
      key: "ownerIds",
      title: defineText("Owner"),
      renderLabel: (value) => ownerNames?.[value] ?? truncateId(value),
    },
  ];
}

export function SearchFacetsSidebar({
  facets,
  filters,
  onFiltersChange,
  projectNames,
  ownerNames,
}: SearchFacetsSidebarProps) {
  const { t: i18nT } = useI18n();
  const sections = buildSections(projectNames, ownerNames);

  return (
    <aside className="hidden w-60 shrink-0 flex-col gap-4 border-r border-border bg-background px-4 py-5 text-sm md:flex">
      <section>
        <label className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 hover:bg-surface-hover">
          <input
            type="checkbox"
            checked={filters.includeArchived}
            onChange={(event) =>
              onFiltersChange({
                ...filters,
                includeArchived: event.currentTarget.checked,
              })
            }
            className="h-3.5 w-3.5 rounded border-border"
          />
          <span className="text-xs">{i18nT("Show archived")}</span>
        </label>
      </section>
      {sections.map((section) => {
        const field = FACET_FIELD_FOR_KEY[section.key];
        const buckets = facets[field] ?? [];
        const active = filters[section.key] as string[];
        // Hide empty sections — avoids cluttering the sidebar with
        // facets that have no data to offer (e.g., no owner assigned
        // to any asset in the current result set).
        if (buckets.length === 0 && active.length === 0) return null;
        return (
          <section key={section.key}>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {i18nT(section.title)}
              </h3>
              {active.length > 0 && (
                <button
                  type="button"
                  aria-label={i18nT("Clear {value0} filter", {
                    value0: i18nT(section.title),
                  })}
                  className="text-xs text-muted-foreground hover:text-foreground"
                  onClick={() =>
                    onFiltersChange(clearFacet(filters, section.key))
                  }
                >
                  <IconX className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <ul className="flex flex-col gap-1">
              {/* Active values first so even hidden-from-buckets
                  filters (e.g., an owner whose project has no
                  other assets this query) stay visible and
                  removable. */}
              {active
                .filter((v) => !buckets.some((b) => b.key === v))
                .map((value) => (
                  <FacetItem
                    key={`active-${value}`}
                    checked
                    label={i18nT(section.renderLabel(value))}
                    count={0}
                    onToggle={() =>
                      onFiltersChange(
                        toggleFacetValue(filters, section.key, value),
                      )
                    }
                  />
                ))}
              {buckets.map((bucket) => (
                <FacetItem
                  key={bucket.key}
                  checked={active.includes(bucket.key)}
                  label={i18nT(section.renderLabel(bucket.key))}
                  count={bucket.count}
                  onToggle={() =>
                    onFiltersChange(
                      toggleFacetValue(filters, section.key, bucket.key),
                    )
                  }
                />
              ))}
            </ul>
          </section>
        );
      })}
    </aside>
  );
}

interface FacetItemProps {
  checked: boolean;
  label: LocalizedText;
  count: number;
  onToggle: () => void;
}

function FacetItem({ checked, label, count, onToggle }: FacetItemProps) {
  const { t: i18nT } = useI18n();
  return (
    <li>
      <label className="flex cursor-pointer items-center justify-between gap-2 rounded px-2 py-1 hover:bg-surface-hover">
        <span className="flex min-w-0 items-center gap-2">
          <input
            type="checkbox"
            checked={checked}
            onChange={onToggle}
            className="h-3.5 w-3.5 rounded border-border"
          />
          <span className="truncate text-xs">{i18nT(label)}</span>
        </span>
        {count > 0 && (
          <span className="text-xs text-muted-foreground">{count}</span>
        )}
      </label>
    </li>
  );
}
