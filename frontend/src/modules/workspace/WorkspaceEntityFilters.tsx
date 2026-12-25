/**
 * Entity-specific filters for the workspace asset list: entity type
 * multi-select plus typed property filters (string/enum, number, date)
 * driven by the ``/ontology/entities/facets`` vocabulary. Applying any
 * of them narrows the list to entity assets server-side.
 *
 * Property metadata loads when the popover opens. Active filter chips
 * render directly from their persisted values.
 */

import { IconChevronDown } from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { useState, type KeyboardEvent } from "react";
import { ShellXIcon } from "@/components/layout/ShellIcons";
import { Input } from "@/components/ui/input";
import { MultiSelectPopover } from "@/components/ui/multi-select-popover";
import type { MultiSelectOption } from "@/components/ui/multi-select-trigger";
import {
  propertyFilterSummary,
  type PropertyFilterValue,
} from "@/lib/propertyFilterParams";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  useWorkspaceEntityFacets,
  type EntityPropertyFacet,
} from "./useWorkspaceEntityFacets";

export interface EntityFilterState {
  entityTypes: string[];
  propertyFilters: Record<string, PropertyFilterValue>;
}

/** Chips beyond this collapse into a "+N more" overflow button so the
 * filter bar keeps a stable height. */
const MAX_VISIBLE_CHIPS = 4;

export function WorkspaceEntityFilters({
  projectId,
  value,
  onChange,
}: {
  projectId: string | undefined;
  value: EntityFilterState;
  onChange: (next: EntityFilterState) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(false);
  const [activeKey, setActiveKey] = useState("");

  const { entityTypes, propertyFilters } = value;
  const propertyEntries = Object.entries(propertyFilters);
  const activeCount = entityTypes.length + propertyEntries.length;
  const { state, activeDetail, retryFacets, retryActiveProperty } =
    useWorkspaceEntityFacets(projectId, open, open ? activeKey : "");

  const applyProperty = (key: string, next: PropertyFilterValue | null) => {
    const nextFilters = { ...propertyFilters };
    if (next === null) {
      delete nextFilters[key];
    } else {
      nextFilters[key] = next;
    }
    onChange({ entityTypes, propertyFilters: nextFilters });
  };

  const chips: { key: string; label: string; onRemove: () => void }[] = [
    ...entityTypes.map((type) => ({
      key: `type:${type}`,
      label: i18nT("type: {type}", { type }),
      onRemove: () =>
        onChange({
          entityTypes: entityTypes.filter((t) => t !== type),
          propertyFilters,
        }),
    })),
    ...propertyEntries.map(([key, filter]) => ({
      key: `prop:${key}`,
      label: propertyFilterSummary(key, filter),
      onRemove: () => applyProperty(key, null),
    })),
  ];
  const visibleChips = chips.slice(0, MAX_VISIBLE_CHIPS);
  const overflowCount = chips.length - visibleChips.length;

  const facets = state.status === "ready" ? state.facets : null;
  const activeFacet =
    activeDetail?.status === "ready" ? activeDetail.facet : null;

  return (
    <>
      <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
        <PopoverPrimitive.Trigger asChild>
          <button
            type="button"
            disabled={!projectId}
            data-testid="filter-entity-toggle"
            aria-label={i18nT("Entity filters")}
            className="bg-background text-foreground border-border focus-visible:outline-primary/70 inline-flex h-7 items-center gap-1 rounded-md border px-2 text-xs focus-visible:outline focus-visible:outline-2 disabled:opacity-50"
          >
            {i18nRich("<tag0> Entity filters {value0} </tag0>", {
              value0: activeCount > 0 ? ` (${activeCount})` : "",
              tag0: (chunks) => (
                <span
                  className={activeCount === 0 ? "text-muted-foreground" : ""}
                >
                  {chunks}
                </span>
              ),
            })}
            <IconChevronDown size={12} className="text-muted-foreground" />
          </button>
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Content
            align="start"
            sideOffset={4}
            collisionPadding={8}
            className="z-50 w-72 rounded-md border bg-popover p-3 text-popover-foreground shadow-md data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0"
          >
            {state.status === "error" ? (
              <div className="flex flex-col gap-2 text-xs">
                <p className="text-destructive">{i18nT(state.message)}</p>
                <button
                  type="button"
                  onClick={retryFacets}
                  className="self-start rounded border border-border px-2 py-1 hover:bg-surface-hover"
                >
                  {i18nT("Retry")}
                </button>
              </div>
            ) : facets === null ? (
              <p className="text-xs text-muted-foreground">
                {i18nT("Loading entity filters...")}
              </p>
            ) : (
              <div className="flex flex-col gap-3">
                {facets.partial && (
                  <p className="text-xs text-muted-foreground">
                    {i18nT(
                      "Some property values are still computing; retry a property below for the latest.",
                    )}
                  </p>
                )}
                <div>
                  <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">
                    {i18nT("Entity types")}
                  </h3>
                  <MultiSelectPopover
                    options={facets.entity_types.map((facet) => ({
                      value: facet.name,
                      label: facet.name,
                      count:
                        facet.count != null && facet.count > 0
                          ? facet.count
                          : undefined,
                    }))}
                    selected={entityTypes}
                    onChange={(next) =>
                      onChange({ entityTypes: next, propertyFilters })
                    }
                    allLabel={defineSourceText("All entity types")}
                    searchPlaceholder={defineSourceText(
                      "Search {value0} types...",
                      { value0: facets.entity_types.length },
                    )}
                    emptyMessage={defineSourceText("No entity types")}
                    ariaLabel={defineSourceText("Filter entity types")}
                    triggerClassName="h-7 w-full"
                  />
                </div>
                <div>
                  <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">
                    {i18nT("Properties")}
                  </h3>
                  <select
                    value={activeKey}
                    onChange={(e) => setActiveKey(e.target.value)}
                    aria-label={i18nT("Filter property")}
                    data-testid="filter-entity-property-key"
                    className="bg-background text-foreground border-border focus-visible:outline-primary/70 w-full rounded-md border px-2 py-1 text-xs focus-visible:outline focus-visible:outline-2"
                  >
                    <option value="">
                      {facets.filterable_properties.length > 0
                        ? i18nT("Select a property ({value0})", {
                            value0: facets.filterable_properties.length,
                          })
                        : i18nT("No filterable properties yet")}
                    </option>
                    {facets.filterable_properties.map((facet) => (
                      <option key={facet.key} value={facet.key}>
                        {facet.key}
                      </option>
                    ))}
                  </select>
                  {activeKey &&
                  (!activeDetail || activeDetail.status === "loading") ? (
                    <p className="mt-2 text-xs text-muted-foreground">
                      {i18nT("Loading property values...")}
                    </p>
                  ) : activeDetail?.status === "error" ? (
                    <div className="mt-2 flex items-center gap-2 text-xs">
                      <span className="text-destructive">
                        {i18nT(activeDetail.message)}
                      </span>
                      <button
                        type="button"
                        className="rounded border border-border px-2 py-1 hover:bg-surface-hover"
                        onClick={retryActiveProperty}
                      >
                        {i18nT("Retry")}
                      </button>
                    </div>
                  ) : activeKey &&
                    activeDetail?.status === "ready" &&
                    !activeFacet ? (
                    <p className="mt-2 text-xs text-muted-foreground">
                      {i18nT("No observed values for this property.")}
                    </p>
                  ) : activeFacet?.pending ? (
                    <div className="mt-2 flex items-center gap-2 text-xs">
                      <span className="text-muted-foreground">
                        {i18nT("Still computing this property's values...")}
                      </span>
                      <button
                        type="button"
                        className="rounded border border-border px-2 py-1 hover:bg-surface-hover"
                        onClick={retryActiveProperty}
                      >
                        {i18nT("Retry")}
                      </button>
                    </div>
                  ) : activeFacet ? (
                    <div className="mt-2">
                      <PropertyFilterControl
                        key={activeFacet.key}
                        facet={activeFacet}
                        value={propertyFilters[activeFacet.key]}
                        onChange={(next) =>
                          applyProperty(activeFacet.key, next)
                        }
                      />
                    </div>
                  ) : null}
                </div>
                {activeCount > 0 && (
                  <button
                    type="button"
                    onClick={() =>
                      onChange({ entityTypes: [], propertyFilters: {} })
                    }
                    className="self-start text-xs text-muted-foreground hover:text-foreground"
                  >
                    {i18nT("Clear entity filters")}
                  </button>
                )}
              </div>
            )}
          </PopoverPrimitive.Content>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
      {visibleChips.map((chip) => (
        <span
          key={chip.key}
          className="flex max-w-56 items-center gap-1 rounded border selection-glass px-1.5 py-0.5 text-caption text-foreground"
        >
          <span className="truncate" title={chip.label}>
            {chip.label}
          </span>
          <button
            type="button"
            onClick={chip.onRemove}
            aria-label={i18nT("Remove {value0} filter", { value0: chip.label })}
            className="shrink-0 rounded p-0.5 hover:bg-selection-fill"
          >
            <ShellXIcon className="h-2.5 w-2.5" />
          </button>
        </span>
      ))}
      {overflowCount > 0 && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="rounded border selection-tint px-1.5 py-0.5 text-caption text-foreground hover:bg-surface-hover"
          aria-label={i18nT("Show {value0} more entity filters", {
            value0: overflowCount,
          })}
        >
          {i18nRich("+ {value0} more", { value0: overflowCount })}
        </button>
      )}
    </>
  );
}

function PropertyFilterControl({
  facet,
  value,
  onChange,
}: {
  facet: EntityPropertyFacet;
  value: PropertyFilterValue | undefined;
  onChange: (next: PropertyFilterValue | null) => void;
}) {
  const { t: i18nT } = useI18n();
  if (facet.value_type === "number") {
    return (
      <NumberBoundsControl facet={facet} value={value} onChange={onChange} />
    );
  }

  if (facet.value_type === "date") {
    const current = value ?? {
      kind: "daterange" as const,
      min: null,
      max: null,
    };
    const commit = (min: string | null, max: string | null) => {
      onChange(min || max ? { kind: "daterange", min, max } : null);
    };
    return (
      <div className="flex flex-col gap-1">
        <Input
          type="date"
          aria-label={i18nT("{value0} start", { value0: facet.key })}
          className="h-7 px-2 text-xs"
          min={toDateInput(facet.min)}
          max={toDateInput(facet.max)}
          value={toDateInput(current.min) ?? ""}
          onChange={(e) =>
            commit(
              e.target.value || null,
              (current.max as string | null) ?? null,
            )
          }
        />
        <Input
          type="date"
          aria-label={i18nT("{value0} end", { value0: facet.key })}
          className="h-7 px-2 text-xs"
          min={toDateInput(facet.min)}
          max={toDateInput(facet.max)}
          value={toDateInput(current.max) ?? ""}
          onChange={(e) =>
            commit(
              (current.min as string | null) ?? null,
              e.target.value || null,
            )
          }
        />
      </div>
    );
  }

  // string / enum / boolean: multi-select over the facet's top values.
  const topValues =
    facet.top_values ??
    (facet.value_type === "boolean"
      ? [
          { value: "true", count: 0 },
          { value: "false", count: 0 },
        ]
      : []);
  const options: MultiSelectOption[] = topValues.map(
    ({ value: raw, count }) => ({
      value: raw,
      label: raw || i18nT("(empty)"),
      count: count > 0 ? count : undefined,
    }),
  );
  return (
    <MultiSelectPopover
      options={options}
      selected={value?.values ?? []}
      onChange={(next) =>
        onChange(next.length > 0 ? { kind: "multi", values: next } : null)
      }
      allLabel={defineSourceText("Any value")}
      searchPlaceholder={defineSourceText("Search {value0} values...", {
        value0: options.length,
      })}
      emptyMessage={defineSourceText("No known values")}
      ariaLabel={defineSourceText("{value0} values", { value0: facet.key })}
      triggerClassName="h-7 w-full"
    />
  );
}

function NumberBoundsControl({
  facet,
  value,
  onChange,
}: {
  facet: EntityPropertyFacet;
  value: PropertyFilterValue | undefined;
  onChange: (next: PropertyFilterValue | null) => void;
}) {
  const { t: i18nT } = useI18n();
  // Drafts commit on blur/Enter so each keystroke does not refetch the list.
  const [minDraft, setMinDraft] = useState(
    value?.min !== null && value?.min !== undefined ? String(value.min) : "",
  );
  const [maxDraft, setMaxDraft] = useState(
    value?.max !== null && value?.max !== undefined ? String(value.max) : "",
  );

  // When the applied filter disappears from outside (chip removed, clear
  // all) the drafts must clear with it, otherwise the next blur would
  // silently re-apply the stale bounds. Render-time previous-value
  // tracking, per the React "storing information from previous renders"
  // docs.
  const [lastApplied, setLastApplied] = useState(value);
  if (value !== lastApplied) {
    setLastApplied(value);
    if (!value) {
      setMinDraft("");
      setMaxDraft("");
    }
  }

  const commit = () => {
    const min = minDraft.trim() === "" ? null : Number(minDraft);
    const max = maxDraft.trim() === "" ? null : Number(maxDraft);
    const validMin = min !== null && Number.isFinite(min) ? min : null;
    const validMax = max !== null && Number.isFinite(max) ? max : null;
    if (validMin === null && validMax === null && !value) return;
    onChange(
      validMin !== null || validMax !== null
        ? { kind: "range", min: validMin, max: validMax }
        : null,
    );
  };

  const commitOnEnter = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") commit();
  };

  return (
    <div className="flex items-center gap-1">
      <Input
        type="number"
        aria-label={i18nT("{value0} minimum", { value0: facet.key })}
        className="h-7 px-2 text-xs"
        placeholder={
          facet.min !== null && facet.min !== undefined
            ? String(facet.min)
            : i18nT("Min")
        }
        value={minDraft}
        onChange={(e) => setMinDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={commitOnEnter}
      />
      <span className="text-caption text-muted-foreground">{i18nT("to")}</span>
      <Input
        type="number"
        aria-label={i18nT("{value0} maximum", { value0: facet.key })}
        className="h-7 px-2 text-xs"
        placeholder={
          facet.max !== null && facet.max !== undefined
            ? String(facet.max)
            : i18nT("Max")
        }
        value={maxDraft}
        onChange={(e) => setMaxDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={commitOnEnter}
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
