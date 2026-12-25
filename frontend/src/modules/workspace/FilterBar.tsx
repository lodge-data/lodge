import { useMemo } from "react";
import { ShellXIcon } from "@/components/layout/ShellIcons";
import { MultiSelectPopover } from "@/components/ui/multi-select-popover";
import type { MultiSelectOption } from "@/components/ui/multi-select-trigger";
import type { PropertyFilterValue } from "@/lib/propertyFilterParams";
import type {
  AssetKind,
  AssetQualityStatus,
  Freshness,
  WorkspaceFacet,
} from "./api";
import { WorkspaceEntityFilters } from "./WorkspaceEntityFilters";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

export interface WorkspaceFilters {
  kinds: AssetKind[];
  freshness: Freshness | null;
  qualityStatuses: AssetQualityStatus[];
  ownerId: string | null;
  tags: string[];
  includeArchived: boolean;
  liveOnly: boolean;
  /** Include operational-stratum entities (digital-twin objects) in the
   * gallery; the default world view hides them in mixed projects. */
  allStrata: boolean;
  /** Entity-type names; applying any narrows the list to entity assets. */
  entityTypes: string[];
  /** Applied entity property filters, keyed by property name. */
  propertyFilters: Record<string, PropertyFilterValue>;
}

export interface OwnerOption {
  id: string;
  display_name: string;
}

interface FilterBarProps {
  projectId: string | undefined;
  filters: WorkspaceFilters;
  facets: WorkspaceFacet[];
  owners: OwnerOption[];
  onChange: (next: WorkspaceFilters) => void;
  showLibraryScope?: boolean;
}

const FRESHNESS_OPTIONS: { value: Freshness; label: LocalizedText }[] = [
  { value: "fresh", label: defineText("Fresh (7d)") },
  { value: "recent", label: defineText("Recent (30d)") },
  { value: "stale", label: defineText("Stale") },
];

const QUALITY_OPTIONS: { value: AssetQualityStatus; label: LocalizedText }[] = [
  { value: "fail", label: defineText("Failing") },
  { value: "error", label: defineText("Errored") },
  { value: "not_run", label: defineText("Not run") },
  { value: "pass", label: defineText("Passing") },
  { value: "no_rules", label: defineText("No rules") },
];

export function FilterBar({
  projectId,
  filters,
  facets,
  owners,
  onChange,
  showLibraryScope = true,
}: FilterBarProps) {
  const { t: i18nT } = useI18n();
  const kindOptions: MultiSelectOption[] = useMemo(
    () =>
      facets.map((facet) => ({
        value: facet.kind,
        label: facet.display_plural,
        count: facet.count > 0 ? facet.count : undefined,
      })),
    [facets],
  );
  const setKinds = (kinds: string[]) =>
    onChange({ ...filters, kinds: kinds as AssetKind[] });

  const setFreshness = (value: Freshness | null) =>
    onChange({ ...filters, freshness: value });
  const setQualityStatus = (value: AssetQualityStatus | null) =>
    onChange({ ...filters, qualityStatuses: value ? [value] : [] });

  const setOwner = (value: string | null) =>
    onChange({ ...filters, ownerId: value });

  const hasActiveFilter =
    filters.kinds.length > 0 ||
    filters.freshness !== null ||
    filters.qualityStatuses.length > 0 ||
    filters.ownerId !== null ||
    filters.tags.length > 0 ||
    filters.includeArchived ||
    filters.liveOnly ||
    filters.allStrata ||
    filters.entityTypes.length > 0 ||
    Object.keys(filters.propertyFilters).length > 0;

  return (
    <div
      className="flex flex-wrap items-center gap-2 px-6 py-3"
      data-testid="workspace-filter-bar"
    >
      {showLibraryScope && (
        <MultiSelectPopover
          options={kindOptions}
          selected={filters.kinds}
          onChange={setKinds}
          allLabel={defineSourceText("All asset types")}
          searchPlaceholder={defineSourceText("Search asset types...")}
          emptyMessage={defineSourceText("No asset types")}
          triggerClassName="h-8 w-56"
          ariaLabel={defineSourceText("Filter asset types")}
        />
      )}

      <WorkspaceEntityFilters
        projectId={projectId}
        value={{
          entityTypes: filters.entityTypes,
          propertyFilters: filters.propertyFilters,
        }}
        onChange={(next) =>
          onChange({
            ...filters,
            entityTypes: next.entityTypes,
            propertyFilters: next.propertyFilters,
          })
        }
      />

      <Separator />

      <Select
        testId="filter-freshness"
        value={filters.freshness ?? ""}
        onChange={(v) => setFreshness((v || null) as Freshness | null)}
        options={[
          { value: "", label: i18nT("Updated") },
          ...FRESHNESS_OPTIONS.map((o) => ({ value: o.value, label: o.label })),
        ]}
      />

      <Select
        testId="filter-quality-status"
        value={filters.qualityStatuses[0] ?? ""}
        onChange={(v) =>
          setQualityStatus((v || null) as AssetQualityStatus | null)
        }
        options={[
          { value: "", label: i18nT("Review Status") },
          ...QUALITY_OPTIONS.map((o) => ({ value: o.value, label: o.label })),
        ]}
      />

      <Select
        testId="filter-owner"
        value={filters.ownerId ?? ""}
        onChange={(v) => setOwner(v || null)}
        options={[
          { value: "", label: i18nT("Any owner") },
          ...owners.map((o) => ({ value: o.id, label: o.display_name })),
        ]}
      />

      {showLibraryScope && (
        <label className="inline-flex items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={filters.includeArchived}
            onChange={(e) =>
              onChange({ ...filters, includeArchived: e.target.checked })
            }
            className="text-primary border-border h-3.5 w-3.5 cursor-pointer rounded"
            data-testid="filter-include-archived"
          />
          <span className="text-muted-foreground">
            {i18nT("Show archived")}
          </span>
        </label>
      )}

      <label className="inline-flex items-center gap-1.5 text-xs">
        <input
          type="checkbox"
          checked={filters.allStrata}
          onChange={(e) =>
            onChange({ ...filters, allStrata: e.target.checked })
          }
          className="text-primary border-border h-3.5 w-3.5 cursor-pointer rounded"
          data-testid="filter-all-strata"
        />
        <span className="text-muted-foreground">
          {i18nT("Operational objects")}
        </span>
      </label>

      <label className="inline-flex items-center gap-1.5 text-xs">
        <input
          type="checkbox"
          checked={filters.liveOnly}
          onChange={(e) => onChange({ ...filters, liveOnly: e.target.checked })}
          className="text-primary border-border h-3.5 w-3.5 cursor-pointer rounded"
          data-testid="filter-live-only"
        />
        <span className="text-muted-foreground">{i18nT("Live")}</span>
      </label>

      {hasActiveFilter && (
        <button
          type="button"
          onClick={() =>
            onChange({
              kinds: [],
              freshness: null,
              qualityStatuses: [],
              ownerId: null,
              tags: [],
              includeArchived: false,
              liveOnly: false,
              allStrata: false,
              entityTypes: [],
              propertyFilters: {},
            })
          }
          className="text-muted-foreground hover:text-foreground ml-auto inline-flex items-center gap-1 text-xs"
          data-testid="filter-clear"
        >
          <ShellXIcon className="h-3.5 w-3.5" />
          {i18nT("Clear filters")}
        </button>
      )}
    </div>
  );
}

function Separator() {
  return <div className="bg-border mx-1 h-5 w-px" aria-hidden />;
}

function Select<T extends string>({
  value,
  onChange,
  options,
  testId,
}: {
  value: T | "";
  onChange: (v: T | "") => void;
  options: { value: T | ""; label: LocalizedText }[];
  testId: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value as T | "")}
      data-testid={testId}
      className="bg-background text-foreground border-border focus-visible:outline-primary/70 rounded-md border px-2 py-1 text-xs focus-visible:outline focus-visible:outline-2"
    >
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {i18nT(o.label)}
        </option>
      ))}
    </select>
  );
}
