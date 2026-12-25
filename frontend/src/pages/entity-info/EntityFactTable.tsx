import { IconChevronRight, IconSearch } from "@tabler/icons-react";
import { useCallback, useMemo, useState, type MouseEvent } from "react";

import { Input } from "@/components/ui/input";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { PropertiesList } from "@/modules/asset-info/PropertiesList";
import { isTechnicalPropertyKey } from "@/modules/asset-info/propertyDisplay";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { PropertyCitationPills } from "@/modules/lineage/PropertyCitationPills";
import type { Citation } from "@/modules/lineage/api";
import { groupCitationsByProperty } from "@/modules/lineage/useAssetCitations";
import { PropertyProvenancePanel } from "@/modules/network-analysis/PropertyProvenanceButton";
import type {
  EntityProfileClaimGroup,
  PropertyProvenanceSummary,
} from "@/modules/network-analysis/types";

import { EntityProfileFieldEditor } from "./EntityProfileFieldEditor";
import {
  buildEntityFacts,
  factEvidenceCount,
  factValueCount,
  filterEntityFacts,
  type EntityFact,
  type FactSectionId,
} from "./entityFactsModel";
import { ComputedValueNotice, StaleValueFlag } from "./ComputedValueStatus";
import {
  computedValuesByProperty,
  type ComputedValue,
  type EntityComputedValues,
} from "./computedValuesModel";
import { SourceChip, SourceList, ValuesMarker } from "./FactRowChips";
import { TemporalPropertyEditor } from "./TemporalPropertyValue";
import { TypedPropertyValue } from "./TypedPropertyValue";
import { typeSchemaFor, type TypeSchema } from "./propertySchema";
import { lodgeRefIfValid } from "../../../../sdks/typescript/src/value_refs";
import { useDatedHistories, type DatedHistories } from "./useDatedHistories";
import {
  propertyLocks,
  propertyWaiting,
  usePropertySources,
  useSavedWithSources,
} from "./usePropertyLocks";
import { WaitingFieldNote } from "./WaitingFieldNote";

const EMPTY_PREVIEW_COUNT = 3;

/**
 * The entity's facts as a dense, sectioned record: one row per fact with its
 * value and a source chip. Evidence, citations and the full source list open
 * under a row on demand; editing is a row action.
 */
export function EntityFactTable({
  projectId,
  entityId,
  entityType,
  properties,
  claims,
  provenance,
  citations,
  onSaved,
}: {
  projectId: string | undefined;
  entityId: string;
  entityType: string;
  properties: Record<string, unknown>;
  claims: readonly EntityProfileClaimGroup[];
  provenance: Record<string, PropertyProvenanceSummary> | null | undefined;
  /** The entity's citations, already loaded by the page. */
  citations: Citation[] | null;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [showEmpty, setShowEmpty] = useState(false);

  const ontology = useAssetFetch<{
    entity_types: Parameters<typeof typeSchemaFor>[0];
  }>(projectId ? `/projects/${projectId}/ontology/effective` : null);
  const schema = useMemo(
    () =>
      ontology.status === "ready"
        ? typeSchemaFor(ontology.data.entity_types, entityType)
        : null,
    [ontology, entityType],
  );
  const sourcesState = usePropertySources(entityId);
  const sources =
    sourcesState.status === "ready" ? sourcesState.data.properties : null;
  const locks = propertyLocks(sourcesState);
  const waiting = propertyWaiting(sourcesState);
  const savedWithSources = useSavedWithSources(sourcesState, onSaved);
  const computedState = useAssetFetch<EntityComputedValues>(
    `/ontology/entities/${entityId}/computed-values`,
  );
  const computed = useMemo(
    () =>
      computedValuesByProperty(
        computedState.status === "ready" ? computedState.data : null,
      ),
    [computedState],
  );
  const refetchComputed = computedState.refetch;
  const rerunAndReload = useCallback(async () => {
    refetchComputed();
    await onSaved();
  }, [refetchComputed, onSaved]);
  const citationsByProperty = useMemo(
    () => (citations ? groupCitationsByProperty(citations) : null),
    [citations],
  );

  const model = useMemo(
    () =>
      buildEntityFacts({
        properties,
        claims,
        provenance,
        schema,
        sources,
        isHidden: isTechnicalPropertyKey,
      }),
    [properties, claims, provenance, schema, sources],
  );
  const temporalNames = useMemo(
    () =>
      [...model.sections.flatMap((section) => section.facts), ...model.empty]
        .filter((fact) => fact.temporal)
        .map((fact) => fact.name),
    [model],
  );
  const { state: histories, reload: reloadHistories } = useDatedHistories(
    projectId,
    entityId,
    temporalNames,
  );
  const savedAndReloaded = useCallback(async () => {
    reloadHistories();
    await savedWithSources();
  }, [reloadHistories, savedWithSources]);

  const visible = useMemo(
    () => filterEntityFacts(model, query),
    [model, query],
  );
  const sourceCount = useMemo(
    () =>
      new Set(
        Object.values(sources ?? {}).flatMap((list) =>
          list.map((source) => `${source.kind}:${source.id}`),
        ),
      ).size,
    [sources],
  );
  const toggle = useCallback((name: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);

  if (ontology.status === "loading") return <EntityFactTableSkeleton />;

  const filtering = query.trim().length > 0;
  const locale = getActiveLocale();
  const sectionLabels: Record<FactSectionId, string> = {
    identity: i18nT("Identity"),
    details: i18nT("Details"),
    over_time: i18nT("Over time"),
    undeclared: i18nT("Not in schema"),
  };
  const rowProps = {
    projectId,
    entityId,
    schema,
    histories,
    citationsByProperty,
    sourcesLoading: sourcesState.status === "loading",
    locks,
    waiting,
    onSaved: savedWithSources,
    onTemporalSaved: savedAndReloaded,
    onToggle: toggle,
    onRerun: rerunAndReload,
  };

  return (
    <div className="@container min-w-0" data-testid="entity-fact-table">
      <div className="mb-2 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="relative min-w-0 flex-1 basis-48 @lg:max-w-xs">
          <IconSearch
            className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={i18nT("Filter facts")}
            aria-label={i18nT("Filter facts")}
            className="h-7 pl-7 text-xs"
          />
        </div>
        <span
          className="shrink-0 text-xs text-muted-foreground"
          aria-live="polite"
        >
          {filtering
            ? i18nT("{shown} of {total} facts", {
                shown: visible.filledCount.toLocaleString(locale),
                total: model.filledCount.toLocaleString(locale),
              })
            : i18nT("{facts, plural, one {# fact} other {# facts}}", {
                facts: model.filledCount,
              })}
          {!filtering && sourceCount > 0
            ? ` · ${i18nT(
                "{sources, plural, one {# source} other {# sources}}",
                {
                  sources: sourceCount,
                },
              )}`
            : null}
        </span>
      </div>
      <div className="min-w-0 border-y border-border">
        {visible.sections.map((section) => (
          <section key={section.id} aria-label={sectionLabels[section.id]}>
            {schema ? (
              <h3 className="border-b border-border bg-muted/30 px-2 py-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
                {sectionLabels[section.id]}
              </h3>
            ) : null}
            {section.facts.map((fact) => (
              <FactRow
                key={fact.name}
                fact={fact}
                computed={computed.get(fact.name)}
                expanded={expanded.has(fact.name)}
                {...rowProps}
              />
            ))}
          </section>
        ))}
        {visible.empty.length > 0 ? (
          <section aria-label={i18nT("Empty")}>
            <button
              type="button"
              aria-expanded={showEmpty || filtering}
              onClick={() => setShowEmpty((open) => !open)}
              className="flex min-h-8 w-full min-w-0 items-center gap-1.5 px-2 py-1 text-left text-xs text-muted-foreground hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <IconChevronRight
                className={cn(
                  "size-3 shrink-0 transition-transform",
                  (showEmpty || filtering) && "rotate-90",
                )}
                aria-hidden
              />
              <span className="min-w-0 break-words">
                {i18nT("Empty: {names} ({count})", {
                  names:
                    visible.empty
                      .slice(0, EMPTY_PREVIEW_COUNT)
                      .map((fact) => fact.label)
                      .join(", ") +
                    (visible.empty.length > EMPTY_PREVIEW_COUNT ? ", ..." : ""),
                  count: visible.empty.length.toLocaleString(locale),
                })}
              </span>
            </button>
            {showEmpty || filtering
              ? visible.empty.map((fact) => (
                  <FactRow
                    key={fact.name}
                    fact={fact}
                    computed={computed.get(fact.name)}
                    expanded={expanded.has(fact.name)}
                    {...rowProps}
                  />
                ))
              : null}
          </section>
        ) : null}
        {sourcesState.status === "ready" && !sourcesState.data.complete ? (
          <p className="px-2 py-1.5 text-xs text-muted-foreground">
            {i18nT(
              "Some sources are not named here. Open a fact to see all of its evidence.",
            )}
          </p>
        ) : null}
        {filtering &&
        visible.sections.length === 0 &&
        visible.empty.length === 0 ? (
          <p className="px-2 py-2 text-xs text-muted-foreground">
            {i18nT("No facts match this filter.")}
          </p>
        ) : null}
      </div>
    </div>
  );
}

const SKELETON_ROWS = 8;

export function EntityFactTableSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="min-w-0"
      aria-busy="true"
      aria-label={i18nT("Loading facts")}
      data-testid="entity-fact-table-skeleton"
    >
      <div className="mb-2 h-7 w-full max-w-xs animate-pulse rounded-md bg-muted" />
      <div className="border-y border-border">
        {Array.from({ length: SKELETON_ROWS }, (_, index) => (
          <div
            key={index}
            className="grid h-8 grid-cols-[minmax(6rem,30%)_minmax(0,1fr)] items-center gap-3 border-b border-border/60 px-2 last:border-b-0"
          >
            <span className="h-3 w-20 animate-pulse rounded bg-muted" />
            <span
              className="h-3 animate-pulse rounded bg-muted"
              style={{ width: `${40 + ((index * 17) % 45)}%` }}
            />
          </div>
        ))}
      </div>
    </div>
  );
}

function FactRow({
  fact,
  computed,
  expanded,
  projectId,
  entityId,
  schema,
  histories,
  citationsByProperty,
  sourcesLoading,
  locks,
  waiting,
  onSaved,
  onTemporalSaved,
  onToggle,
  onRerun,
}: {
  fact: EntityFact;
  /** Set when the value was written by an operation run or pipeline step. */
  computed: ComputedValue | undefined;
  expanded: boolean;
  projectId: string | undefined;
  entityId: string;
  schema: TypeSchema | null;
  histories: DatedHistories;
  citationsByProperty: ReadonlyMap<string, Citation[]> | null;
  sourcesLoading: boolean;
  /** Why each property cannot be edited in Lodge now; absent ones can be. */
  locks: Readonly<Record<string, string>>;
  /** Where each property's saved edits go once Lodge may edit the source. */
  waiting: Readonly<Record<string, (string | null)[]>>;
  onSaved: () => void | Promise<void>;
  onTemporalSaved: () => void | Promise<void>;
  onToggle: (name: string) => void;
  onRerun: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [listOpen, setListOpen] = useState(false);
  const evidenceCount = factEvidenceCount(fact);
  const valueCount = factValueCount(fact);
  const conflict = fact.claim?.has_conflict === true;
  const listed = Array.isArray(fact.value) && fact.value.length > 1;
  const citations = citationsByProperty?.get(fact.name.toLowerCase()) ?? [];
  const detailId = `fact-detail-${fact.name}`;

  // A click anywhere on the row opens its detail, except on the row's own
  // controls (edit, history, links), which keep their own meaning.
  function onRowClick(event: MouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    const control = target.closest(
      "button, a, input, textarea, select, [role='dialog']",
    );
    if (control && control !== event.currentTarget) return;
    onToggle(fact.name);
  }

  return (
    <div
      className="border-b border-border/60 last:border-b-0"
      data-testid="entity-fact-row"
    >
      <div
        className={cn(
          "group grid min-h-8 cursor-pointer grid-cols-[minmax(6rem,30%)_minmax(0,1fr)] items-start gap-x-3 px-2 py-1.5 hover:bg-surface-hover @2xl:grid-cols-[minmax(8rem,14rem)_minmax(0,1fr)]",
          expanded && "bg-muted/30",
        )}
        onClick={onRowClick}
        // Tagged like an app value: a right-click on the row opens the value
        // source menu (source row, lineage, why this value).
        {...lodgeRefIfValid(entityId, fact.name)}
      >
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={expanded ? detailId : undefined}
          onClick={() => onToggle(fact.name)}
          className="flex min-w-0 items-start gap-1 rounded-sm text-left text-xs leading-5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <IconChevronRight
            className={cn(
              "mt-1 size-3 shrink-0 opacity-50 transition-transform",
              expanded && "rotate-90",
            )}
            aria-hidden
          />
          <span className="min-w-0 break-words">{fact.label}</span>
        </button>
        <div className="flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1">
          <div className="min-w-0 flex-1 basis-40 break-words text-sm leading-5">
            {listed && !listOpen ? (
              <PropertiesList value={(fact.value as unknown[])[0]} />
            ) : (
              <TypedPropertyValue
                entityId={entityId}
                name={fact.name}
                value={fact.value}
                schema={schema}
                histories={histories}
                onSaved={onTemporalSaved}
              />
            )}
          </div>
          <div className="ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-1.5">
            <StaleValueFlag value={computed} />
            {valueCount > 1 ? (
              <ValuesMarker
                count={valueCount}
                conflict={conflict}
                open={listed ? listOpen : expanded}
                onClick={() =>
                  listed ? setListOpen((open) => !open) : onToggle(fact.name)
                }
              />
            ) : null}
            {evidenceCount > 1 ? (
              <span className="text-caption tabular-nums text-muted-foreground">
                {i18nT("{count} evidence", {
                  count: evidenceCount.toLocaleString(getActiveLocale()),
                })}
              </span>
            ) : null}
            <SourceChip
              fact={fact}
              loading={sourcesLoading}
              onClick={() => onToggle(fact.name)}
            />
            <WaitingFieldNote places={waiting[fact.name]} />
            <div className="flex items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100">
              {fact.temporal ? (
                <TemporalPropertyEditor
                  entityId={entityId}
                  property={fact.name}
                  initialValue={fact.value}
                  onSaved={onTemporalSaved}
                  lockedReason={locks[fact.name]}
                />
              ) : (
                <EntityProfileFieldEditor
                  entityId={entityId}
                  field={{
                    kind: "property",
                    name: fact.name,
                    value: fact.value,
                  }}
                  onSaved={onSaved}
                  projectId={projectId}
                  lockedReason={locks[fact.name]}
                />
              )}
            </div>
          </div>
        </div>
      </div>
      {expanded ? (
        <div
          id={detailId}
          className="grid gap-2 border-t border-border/60 bg-muted/20 px-2 py-2 text-xs @2xl:pl-[calc(14rem+1.25rem)]"
        >
          {computed ? (
            <ComputedValueNotice value={computed} onRerun={onRerun} />
          ) : null}
          {fact.sources.length > 0 ? (
            <SourceList projectId={projectId} sources={fact.sources} />
          ) : null}
          {projectId && citations.length > 0 ? (
            <PropertyCitationPills
              citations={citations}
              projectId={projectId}
              attachedAsset={{ kind: "entity", id: entityId }}
            />
          ) : null}
          <PropertyProvenancePanel
            projectId={projectId}
            entityId={entityId}
            propertyName={fact.name}
          />
        </div>
      ) : null}
    </div>
  );
}
