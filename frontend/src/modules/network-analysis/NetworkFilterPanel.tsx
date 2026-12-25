/**
 * Filter panel for the network workspace.
 *
 * Two render paths sharing the same shell:
 *
 * 1. **Entity source** (``mode === "entities"``): the historical
 *    panel — hardcoded controls for entity types and relationship
 *    types against the document-extraction pipeline.
 * 2. **Mapping source** (``mode === "mapping"``): controls are
 *    generated from the mapping's ``filters`` catalog + the
 *    ``/facets`` payload. Column names come from the mapping; the
 *    panel carries zero hardcoded field knowledge.
 */

import { useMemo } from "react";
import { Input } from "@/components/ui/input";
import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import { WorkspaceEntityFilters } from "@/modules/workspace/WorkspaceEntityFilters";
import type {
  GraphMeta,
  MappingConfig,
  MappingFacets,
  MappingFilterSpec,
  MappingFilterValue,
  MappingFilters,
  NetworkFilters,
} from "./types";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface EntityPanelProps {
  mode: "entities";
  meta: GraphMeta | null;
  filters: NetworkFilters;
  typeColorMap: Record<string, string>;
  collapsed: boolean;
  projectId: string | null;
  onFilterChange: (filters: Partial<NetworkFilters>) => void;
}

interface MappingPanelProps {
  mode: "mapping";
  mapping: MappingConfig | null;
  facets: MappingFacets;
  filters: MappingFilters;
  collapsed: boolean;
  onFilterChange: (filters: MappingFilters) => void;
  onResetFilters: () => void;
}

export type NetworkFilterPanelProps = EntityPanelProps | MappingPanelProps;

export function NetworkFilterPanel(props: NetworkFilterPanelProps) {
  if (props.mode === "mapping") {
    return <MappingFilterPanel {...props} />;
  }
  return <EntityFilterPanel {...props} />;
}

// ---------------------------------------------------------------------------
// Entity-source panel (unchanged behavior from the pre-mapping workspace)
// ---------------------------------------------------------------------------

// Stable empty fallback so memoised options arrays don't bust when meta
// is null — a fresh ``{}`` per render would re-trigger every useMemo.
const EMPTY_COUNTS: Record<string, number> = {};

function EntityFilterPanel({
  meta,
  filters,
  typeColorMap,
  collapsed,
  projectId,
  onFilterChange,
}: EntityPanelProps) {
  const { t: i18nT } = useI18n();
  const typeCounts = meta?.type_counts ?? EMPTY_COUNTS;
  const relCounts = meta?.relationship_type_counts ?? EMPTY_COUNTS;

  const handleEntityTypesChange = (next: string[]) => {
    onFilterChange({ entity_types: next });
  };

  const handleRelTypesChange = (next: string[]) => {
    onFilterChange({ relationship_types: next });
  };

  const toggleEntityType = (type: string) => {
    const current = filters.entity_types;
    handleEntityTypesChange(
      current.includes(type)
        ? current.filter((t) => t !== type)
        : [...current, type],
    );
  };

  const relTypeOptions = useMemo<MultiSelectOption[]>(
    () =>
      Object.entries(relCounts).map(([type, count]) => ({
        value: type,
        label: type.replace(/_/g, " "),
        count,
      })),
    [relCounts],
  );

  return (
    <div className="flex h-full flex-col bg-card">
      {collapsed ? (
        <div className="flex flex-col items-center gap-2 p-2">
          {Object.entries(typeCounts).map(([type]) => (
            <button
              key={type}
              onClick={() => toggleEntityType(type)}
              title={type}
              className={`h-3 w-3 rounded-full transition-opacity ${
                filters.entity_types.length === 0 ||
                filters.entity_types.includes(type)
                  ? "opacity-100"
                  : "opacity-30"
              }`}
              style={{ backgroundColor: typeColorMap[type] ?? "#666" }}
            />
          ))}
        </div>
      ) : (
        <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-3 text-sm">
          <div className="flex flex-wrap items-center gap-1">
            <WorkspaceEntityFilters
              projectId={projectId ?? undefined}
              value={{
                entityTypes: filters.entity_types,
                propertyFilters: filters.property_filters ?? {},
              }}
              onChange={(next) =>
                onFilterChange({
                  entity_types: next.entityTypes,
                  property_filters: next.propertyFilters,
                })
              }
            />
          </div>

          {relTypeOptions.length > 0 && (
            <div>
              <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">
                {i18nT("Relationships")}
              </h3>
              <MultiSelectPopover
                options={relTypeOptions}
                selected={filters.relationship_types}
                onChange={handleRelTypesChange}
                allLabel={defineSourceText("All relationships")}
                searchPlaceholder={defineSourceText("Search {value0} relationships…", { value0: relTypeOptions.length })}
                ariaLabel={defineSourceText("Relationship types")}
              />
            </div>
          )}

          {filters.center_entity_ids.length > 0 && (
            <button
              onClick={() => onFilterChange({ center_entity_ids: [] })}
              className="rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover"
            >
              {i18nT("Back to global window")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Mapping-source panel (catalog in, controls out)
// ---------------------------------------------------------------------------

function MappingFilterPanel({
  mapping,
  facets,
  filters,
  collapsed,
  onFilterChange,
  onResetFilters,
}: MappingPanelProps) {
  const { t: i18nT } = useI18n();
  if (collapsed) {
    return (
      <div
        className="flex h-full flex-col items-center gap-2 bg-card p-2"
        aria-label={i18nT("Filters collapsed")}
      />
    );
  }

  const specs = mapping?.filters ?? [];
  const hasActive = Object.values(filters).some((v) =>
    Array.isArray(v)
      ? v.length > 0
      : (v.min ?? null) !== null || (v.max ?? null) !== null,
  );

  return (
    <div className="flex h-full flex-col bg-card">
      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-3 text-sm">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-muted-foreground">
            {i18nT("Filters")}
          </h3>
          {hasActive && (
            <button
              onClick={onResetFilters}
              className="rounded border border-border px-1.5 py-0.5 text-caption hover:bg-surface-hover"
            >
              {i18nT("Reset")}
            </button>
          )}
        </div>

        {specs.length === 0 && (
          <p className="text-xs text-muted-foreground">
            {i18nT("No filters configured for this mapping.")}
          </p>
        )}

        {specs.map((spec) => (
          <MappingFilterControl
            key={spec.col}
            spec={spec}
            facet={facets[spec.col]}
            value={filters[spec.col]}
            onChange={(next) => onFilterChange({ [spec.col]: next })}
          />
        ))}
      </div>
    </div>
  );
}

interface ControlProps {
  spec: MappingFilterSpec;
  facet: MappingFacets[string] | undefined;
  value: MappingFilterValue | undefined;
  onChange: (next: MappingFilterValue) => void;
}

export function MappingFilterControl({
  spec,
  facet,
  value,
  onChange,
}: ControlProps) {
  const { t: i18nT } = useI18n();
  const label = spec.display_name?.trim() || spec.col;

  if (spec.type === "multi") {
    const values = facet?.type === "multi" ? facet.values : [];
    const selected = Array.isArray(value) ? value : [];
    return (
      <MultiFilterControl
        label={label}
        values={values}
        selected={selected}
        onChange={onChange}
      />
    );
  }

  if (spec.type === "range") {
    const lo = facet?.type === "range" ? (facet.min ?? 0) : 0;
    const hi = facet?.type === "range" ? (facet.max ?? 0) : 0;
    const current =
      value && !Array.isArray(value)
        ? value
        : { min: null as number | null, max: null as number | null };
    const currentMin =
      typeof current.min === "number"
        ? current.min
        : typeof current.min === "string"
          ? Number(current.min)
          : lo;
    const currentMax =
      typeof current.max === "number"
        ? current.max
        : typeof current.max === "string"
          ? Number(current.max)
          : hi;
    return (
      <div>
        <h4 className="mb-1.5 text-xs font-semibold text-foreground">
          {label}
        </h4>
        <div className="flex items-center gap-1 text-caption text-muted-foreground">
          <span>{currentMin}</span>
          <span className="flex-1" />
          <span>{currentMax}</span>
        </div>
        <input
          aria-label={i18nT("{value0} lower bound", { value0: label })}
          type="range"
          min={lo}
          max={hi}
          value={currentMin}
          onChange={(e) => {
            const nextMin = Number(e.target.value);
            onChange({
              min: nextMin === lo ? null : nextMin,
              max: current.max as number | null,
            });
          }}
          className="w-full accent-primary"
        />
        <input
          aria-label={i18nT("{value0} upper bound", { value0: label })}
          type="range"
          min={lo}
          max={hi}
          value={currentMax}
          onChange={(e) => {
            const nextMax = Number(e.target.value);
            onChange({
              min: current.min as number | null,
              max: nextMax === hi ? null : nextMax,
            });
          }}
          className="w-full accent-primary"
        />
      </div>
    );
  }

  // daterange
  const loStr = facet?.type === "daterange" ? (facet.min ?? "") : "";
  const hiStr = facet?.type === "daterange" ? (facet.max ?? "") : "";
  const current =
    value && !Array.isArray(value)
      ? value
      : { min: null as string | null, max: null as string | null };
  return (
    <div>
      <h4 className="mb-1.5 text-xs font-semibold text-foreground">{label}</h4>
      <div className="flex flex-col gap-1">
        <Input
          type="date"
          aria-label={i18nT("{value0} start", { value0: label })}
          className="h-7 px-2 text-xs"
          min={toDateInput(loStr)}
          max={toDateInput(hiStr)}
          value={toDateInput(current.min) ?? ""}
          onChange={(e) =>
            onChange({
              min: e.target.value || null,
              max: (current.max as string | null) ?? null,
            })
          }
        />
        <Input
          type="date"
          aria-label={i18nT("{value0} end", { value0: label })}
          className="h-7 px-2 text-xs"
          min={toDateInput(loStr)}
          max={toDateInput(hiStr)}
          value={toDateInput(current.max) ?? ""}
          onChange={(e) =>
            onChange({
              min: (current.min as string | null) ?? null,
              max: e.target.value || null,
            })
          }
        />
      </div>
    </div>
  );
}

function MultiFilterControl({
  label,
  values,
  selected,
  onChange,
}: {
  label: string;
  values: (string | number | null)[];
  selected: string[];
  onChange: (next: string[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const options = useMemo<MultiSelectOption[]>(
    () =>
      values.map((raw) => {
        const v = raw === null ? "" : String(raw);
        return { value: v, label: v || i18nT(defineText("(empty)")) };
      }),
    [i18nT, values],
  );
  return (
    <div>
      <h4 className="mb-1.5 text-xs font-semibold text-foreground">{label}</h4>
      <MultiSelectPopover
        options={options}
        selected={selected}
        onChange={onChange}
        allLabel={defineSourceText("All")}
        searchPlaceholder={defineSourceText("Search {value0} {value1}…", { value0: options.length, value1: label })}
        ariaLabel={label}
      />
    </div>
  );
}

// ISO 8601 dates / datetimes -> YYYY-MM-DD for native <input type="date">.
function toDateInput(
  value: string | number | null | undefined,
): string | undefined {
  if (value === null || value === undefined || value === "") return undefined;
  const s = String(value);
  if (s.length >= 10) {
    const head = s.slice(0, 10);
    if (/^\d{4}-\d{2}-\d{2}$/.test(head)) return head;
  }
  return undefined;
}
