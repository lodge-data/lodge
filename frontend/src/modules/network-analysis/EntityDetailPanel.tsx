import { IconArrowRight, IconExternalLink } from "@tabler/icons-react";
import { useMemo, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { CitationsList } from "@/modules/lineage/CitationsList";
import {
  groupCitationsByProperty,
  useAssetCitations,
} from "@/modules/lineage/useAssetCitations";
import {
  buildDisplayFacts,
  formatOperationalFactValue,
  operationalFactEntries,
  operationalFactLabel,
  referenceFactEntries,
} from "./entityDetailFacts";
import { EntityFactRows } from "./EntityFactRows";
import { EntityReferenceFacts } from "./EntityReferenceFacts";
import { sourcedClaimGroups } from "./entityDetailCounts";
import {
  CloseButton,
  EntityDetailBodySkeleton,
  MiniStat,
  Section,
} from "./EntityDetailPanelParts";
import { AttentionSection } from "@/modules/operations/AttentionSection";
import { ObjectLifecycleSection } from "@/modules/operations/ObjectLifecycleSection";
import { EntityTemporalSnapshot } from "./EntityTemporalSnapshot";
import { EntityMediaSection } from "./EntityMediaSection";
import { EntityActionPreview } from "./EntityActionPreview";
import { EntityDetailHeader } from "./EntityDetailHeader";
import {
  EntityInspectorTabs,
  type EntityInspectorTab,
} from "./EntityInspectorTabs";
import { EntityOperationsRail } from "./EntityOperationsRail";
import { useNetworkPaneViewMode } from "./paneViewModeContext";
import {
  relationshipLocatorLabel,
  relationshipStatusLabel,
  relationshipTypeLabel,
} from "./relationshipReadModel";
import {
  formatEntityCount,
  formatEntityMetric,
  formatWindowedEntityCount,
  relationshipActiveAt,
} from "./entityDetailPresentation";
import type { EntityDetail } from "./types";
import type { OperationRunSummary } from "@/modules/approvals/api";
import type {
  GeoActionSimulation,
  GeoProjectedEntityState,
} from "./geo/geoActionSimulation";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface EntityDetailPanelProps {
  entity: EntityDetail | null;
  projectId: string | null;
  loading?: boolean;
  asOfEpochSeconds?: number | null;
  onClose: () => void;
  onExploreAround?: (entityId: string) => void;
  onNavigate: (entityId: string) => void;
  onFindPath?: (fromId: string) => void;
  onOpenActions?: (operationId?: string) => void;
  canUseActions?: boolean;
  actionEntityId?: string | null;
  projectedState?: GeoProjectedEntityState | null;
  onPreviewAction?: (simulation: GeoActionSimulation) => void;
  onCompareWorldSnapshot?: (snapshotId: string) => void;
  onReplaySpatialOutcome?: (run: OperationRunSummary) => void;
  onCompareSpatialOutcomes?: (runs: readonly OperationRunSummary[]) => void;
  overviewAddon?: ReactNode;
}

export function EntityDetailPanel({
  entity,
  projectId,
  loading = false,
  asOfEpochSeconds = null,
  onClose,
  onExploreAround,
  onNavigate,
  onFindPath,
  onOpenActions,
  canUseActions = false,
  actionEntityId = null,
  projectedState = null,
  onPreviewAction,
  onCompareWorldSnapshot,
  onReplaySpatialOutcome,
  onCompareSpatialOutcomes,
  overviewAddon,
}: EntityDetailPanelProps) {
  const { t: i18nT } = useI18n();
  const [tabSelection, setTabSelection] = useState<{
    entityId: string | null;
    tab: EntityInspectorTab;
  }>({ entityId: entity?.id ?? null, tab: "overview" });
  const viewMode = useNetworkPaneViewMode();
  const showGraphActions = viewMode === "relational";
  const showPropertiesByDefault = viewMode !== "relational";
  const actionsAvailable =
    !showGraphActions && canUseActions && Boolean(onOpenActions);
  const requestedTab =
    tabSelection.entityId === entity?.id ? tabSelection.tab : "overview";
  const tab =
    (requestedTab === "actions" && !actionsAvailable) ||
    (requestedTab === "simulation" && !projectedState)
      ? "overview"
      : requestedTab;
  const setTab = (nextTab: EntityInspectorTab) =>
    setTabSelection({ entityId: entity?.id ?? null, tab: nextTab });
  const previewOnly = loading || entity?.detail_status === "preview";
  const citationsEntityId = previewOnly ? undefined : entity?.id;
  const { citations } = useAssetCitations("entity", citationsEntityId);
  const citationsByProperty = useMemo(
    () => (citations ? groupCitationsByProperty(citations) : null),
    [citations],
  );

  if (loading && !entity) {
    return (
      <aside className="flex h-full flex-col overflow-hidden bg-card">
        <header className="border-b border-border px-3 py-2">
          <div className="flex items-start gap-2">
            <Skeleton className="size-8 shrink-0 rounded" />
            <div className="min-w-0 flex-1">
              <Skeleton className="h-4 w-32 rounded" />
              <Skeleton className="mt-1.5 h-4 w-20 rounded-sm" />
            </div>
            <CloseButton onClose={onClose} />
          </div>
        </header>
        <div className="min-h-0 flex-1 space-y-3 overflow-hidden px-3 py-2">
          <div className="grid grid-cols-2 gap-1.5">
            {Array.from({ length: 4 }).map((_, index) => (
              <Skeleton
                key={index}
                className="h-12 rounded border border-border bg-muted/25"
              />
            ))}
          </div>
          <div className="space-y-2">
            <Skeleton className="h-3 w-20 rounded" />
            <Skeleton className="h-16 rounded border border-border bg-muted/25" />
          </div>
          <div className="space-y-2">
            <Skeleton className="h-3 w-24 rounded" />
            <Skeleton className="h-24 rounded border border-border bg-muted/25" />
          </div>
        </div>
      </aside>
    );
  }
  if (!entity) return null;

  const profile = entity.profile ?? null;
  const displayName = profile?.display_name || entity.canonical_name;
  const displaySummary = profile?.summary || entity.context_summary;
  const asserted = new Set(sourcedClaimGroups(entity).map((claim) => claim.property_name));
  const facts = buildDisplayFacts(profile?.properties ?? entity.properties, displayName, asserted);
  const operationalFacts = operationalFactEntries(facts);
  const projectedFacts = projectedState
    ? buildDisplayFacts(projectedState.properties, "")
    : [];
  const referenceFacts = referenceFactEntries(facts).filter(
    ([key]) => key.trim().toLowerCase() !== "summary",
  );
  // Where properties show by default (every pane but the relational graph),
  // the reference facts belong in the one Details section rather than a
  // second section of the same name.
  const inlineReferenceFacts = showPropertiesByDefault ? referenceFacts : [];
  const relationshipsAtTime =
    asOfEpochSeconds === null
      ? entity.relationships
      : entity.relationships.filter((relationship) =>
          relationshipActiveAt(relationship, asOfEpochSeconds),
        );
  const visibleRelationships = relationshipsAtTime.slice(0, 32);
  const relationshipsWindow = entity.relationships_window;
  const relationshipCountLabel =
    asOfEpochSeconds === null
      ? formatWindowedEntityCount(
          relationshipsWindow?.total ??
            relationshipsWindow?.returned ??
            entity.relationships.length,
          relationshipsWindow?.total == null &&
            Boolean(relationshipsWindow?.has_more),
        )
      : defineSourceText("{value0} active", { value0: relationshipsAtTime.length });
  const moreRelationships =
    relationshipsWindow?.has_more ||
    relationshipsAtTime.length > visibleRelationships.length;
  const stats = [
    {
      label: i18nT("Mentions"),
      value: formatEntityCount(entity.mention_count),
    },
    {
      label: i18nT("Sources"),
      value: formatEntityCount(entity.source_documents?.length ?? 0),
    },
    {
      label: i18nT("Degree"),
      value: formatEntityMetric(entity.metrics.degree),
    },
    {
      label: i18nT("Rank"),
      value: formatEntityMetric(entity.metrics.pagerank),
    },
  ];
  const provenance = profile?.provenance_summary;
  // Preview payloads omit the detail sections, so keep their body visibly
  // loading until the full record arrives.
  const detailPending =
    loading &&
    !profile &&
    !displaySummary &&
    facts.length === 0 &&
    visibleRelationships.length === 0;

  return (
    <aside className="flex h-full flex-col overflow-hidden bg-card">
      <EntityDetailHeader
        entityId={entity.id}
        displayName={displayName}
        entityType={{
          name: entity.entity_type,
          displayName: entity.entity_type_display_name,
          icon: entity.entity_type_icon,
          color: entity.entity_type_color,
        }}
        showGraphActions={showGraphActions}
        onClose={onClose}
        onExploreAround={onExploreAround}
        onFindPath={onFindPath}
      />

      {!showGraphActions && (actionsAvailable || projectedState) ? (
        <EntityInspectorTabs
          active={tab}
          showActions={actionsAvailable}
          showSimulation={Boolean(projectedState)}
          onChange={setTab}
        />
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2 text-xs">
        {tab === "actions" && actionsAvailable && projectId ? (
          <EntityOperationsRail
            key={actionEntityId ?? entity.id}
            entityId={actionEntityId ?? entity.id}
            projectId={projectId}
            onReview={(operationId) => onOpenActions!(operationId)}
            onPreview={onPreviewAction}
            onCompareWorldSnapshot={onCompareWorldSnapshot}
            onReplaySpatialOutcome={onReplaySpatialOutcome}
            onCompareSpatialOutcomes={onCompareSpatialOutcomes}
          />
        ) : null}

        {tab === "simulation" && projectedState ? (
          <>
            <Section
              title={i18nT("Projected state · {value0}", {
                value0: projectedState.planLabel,
              })}
            >
              <EntityFactRows
                facts={projectedFacts}
                entity={entity}
                projectId={null}
                citationsByProperty={null}
                formatValue={formatOperationalFactValue}
                formatLabel={operationalFactLabel}
              />
            </Section>
            <p className="mt-3 border-y border-border py-2 leading-4 text-muted-foreground">
              {i18nT(
                "Use the simulation timeline to inspect this entity before and after each projected event.",
              )}
            </p>
          </>
        ) : null}

        {tab === "overview" ? (
          <>
            {detailPending ? <EntityDetailBodySkeleton /> : null}

            {showGraphActions ? (
              <>
                <AttentionSection entityId={entity.id} projectId={projectId} />
                <ObjectLifecycleSection entityId={entity.id} />
              </>
            ) : null}

            {actionsAvailable ? (
              <EntityActionPreview
                entityId={actionEntityId ?? entity.id}
                onOpenActions={() => setTab("actions")}
              />
            ) : null}

            {overviewAddon}

            {projectedFacts.length > 0 ? (
              <Section
                title={i18nT("Projected state · {value0}", {
                  value0: projectedState!.planLabel,
                })}
              >
                <EntityFactRows
                  facts={projectedFacts}
                  entity={entity}
                  projectId={null}
                  citationsByProperty={null}
                  formatValue={formatOperationalFactValue}
                  formatLabel={operationalFactLabel}
                />
              </Section>
            ) : null}

            {operationalFacts.length > 0 || inlineReferenceFacts.length > 0 ? (
              <Section title={i18nT("Details")}>
                {operationalFacts.length > 0 ? (
                  <EntityFactRows
                    facts={operationalFacts}
                    entity={entity}
                    projectId={projectId}
                    citationsByProperty={citationsByProperty}
                    formatValue={formatOperationalFactValue}
                    formatLabel={operationalFactLabel}
                  />
                ) : null}
                {inlineReferenceFacts.length > 0 ? (
                  <EntityFactRows
                    facts={inlineReferenceFacts}
                    entity={entity}
                    projectId={projectId}
                    citationsByProperty={citationsByProperty}
                  />
                ) : null}
              </Section>
            ) : null}

            {displaySummary ? (
              <Section title={i18nT("Context")}>
                <p className="max-h-24 overflow-y-auto leading-5 text-muted-foreground">
                  {displaySummary}
                </p>
              </Section>
            ) : null}

            {projectId && !previewOnly ? (
              <div className="mt-3 border-t border-border pt-2">
                <EntityMediaSection
                  entityId={entity.id}
                  projectId={projectId}
                  citations={citations}
                />
              </div>
            ) : null}

            {showPropertiesByDefault ? null : (
              <EntityReferenceFacts
                facts={referenceFacts}
                entity={entity}
                projectId={projectId}
                citationsByProperty={citationsByProperty}
              />
            )}

            <EntityTemporalSnapshot
              entityId={entity.id}
              projectId={projectId}
              asOfEpochSeconds={asOfEpochSeconds}
            />

            {entity.detail_status === "summary" && visibleRelationships.length === 0 ? (
              <Section title={i18nT("Links")} testId="entity-links-pending">
                <div aria-hidden className="space-y-1.5">
                  <Skeleton className="h-11 rounded border border-border bg-muted/25" />
                  <Skeleton className="h-11 rounded border border-border bg-muted/25" />
                </div>
              </Section>
            ) : null}

            {visibleRelationships.length > 0 ? (
              <Section
                title={i18nT("Links ({value0})", {
                  value0: relationshipCountLabel,
                })}
              >
                <div className="space-y-1.5">
                  {visibleRelationships.map((rel, index) => (
                    <button
                      key={rel.id ?? `${rel.entity_id}-${index}`}
                      type="button"
                      onClick={() => onNavigate(rel.entity_id)}
                      className="group w-full rounded border border-border bg-background p-2 text-left hover:border-selection-border hover:bg-surface-hover"
                    >
                      <div className="flex min-w-0 items-center gap-1.5">
                        <IconArrowRight
                          className={cn(
                            "size-3 shrink-0 text-muted-foreground group-hover:text-primary",
                            rel.direction === "incoming" && "rotate-180",
                          )}
                        />
                        <span className="min-w-0 flex-1 truncate font-medium text-foreground">
                          {rel.entity_name}
                        </span>
                        <IconExternalLink className="size-3 shrink-0 text-muted-foreground" />
                      </div>
                      <div className="mt-1 flex min-w-0 items-center gap-1.5 text-caption text-muted-foreground">
                        <span className="truncate">
                          {relationshipTypeLabel(rel.relationship_type)}
                        </span>
                        <span aria-hidden="true">/</span>
                        <span className="shrink-0 capitalize">
                          {rel.entity_type}
                        </span>
                      </div>
                      {relationshipStatusLabel(rel) ||
                      relationshipLocatorLabel(rel) ? (
                        <div className="mt-1 truncate text-caption text-muted-foreground">
                          {relationshipStatusLabel(rel) ||
                            relationshipLocatorLabel(rel)}
                        </div>
                      ) : null}
                    </button>
                  ))}
                  {moreRelationships ? (
                    <div className="rounded border border-dashed border-border px-2 py-1.5 text-center text-caption text-muted-foreground">
                      {i18nT("More links available")}
                    </div>
                  ) : null}
                </div>
              </Section>
            ) : null}

            {entity.aliases.length > 1 ? (
              <Section title={i18nT("Other names")}>
                <div className="flex max-h-24 flex-wrap gap-1 overflow-y-auto">
                  {entity.aliases.slice(0, 24).map((alias) => (
                    <Badge
                      key={alias}
                      variant="outline"
                      className="max-w-full rounded-sm"
                    >
                      <span className="truncate">{alias}</span>
                    </Badge>
                  ))}
                </div>
              </Section>
            ) : null}

            {projectId && !previewOnly ? (
              <details className="mb-3 mt-3 border-t border-border pt-2">
                <summary className="cursor-pointer text-caption font-semibold text-muted-foreground hover:text-foreground">
                  {i18nT("Evidence & record metrics")}
                </summary>
                <div className="mt-2 grid grid-cols-2 gap-1.5">
                  {stats.map((stat) => (
                    <MiniStat
                      key={stat.label}
                      label={stat.label}
                      value={stat.value}
                    />
                  ))}
                  {profile ? (
                    <>
                      <MiniStat
                        label={defineSourceText("Freshness")}
                        value={profile.freshness.status}
                      />
                      <MiniStat
                        label={defineSourceText("Evidence")}
                        value={formatEntityCount(
                          provenance?.evidence_count ?? 0,
                        )}
                      />
                      <MiniStat
                        label={defineSourceText("Claims")}
                        value={formatEntityCount(
                          sourcedClaimGroups(entity).length,
                        )}
                      />
                      <MiniStat
                        label={defineSourceText("Conflicts")}
                        value={formatEntityCount(
                          provenance?.conflict_count ?? 0,
                        )}
                        tone={
                          (provenance?.conflict_count ?? 0) > 0
                            ? "warn"
                            : "default"
                        }
                      />
                    </>
                  ) : null}
                </div>
                <Section
                  title={i18nT("Evidence")}
                  testId="entity-citations-section"
                >
                  <CitationsList
                    kind="entity"
                    assetId={entity.id}
                    projectId={projectId}
                    excludeTargetProperty="media"
                  />
                </Section>
              </details>
            ) : null}
          </>
        ) : null}
      </div>
    </aside>
  );
}
