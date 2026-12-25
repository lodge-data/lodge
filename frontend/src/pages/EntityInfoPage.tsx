import { lazy, Suspense, useState } from "react";
import { groupRelationshipRows } from "./entity-info/entityRelationshipsListModel";
import { useNavigate, useParams } from "react-router-dom";
import { ASSET_INFO_LOADING_PROFILES } from "@/components/layout/assetInfoLoadingProfiles";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  AssetInfoSectionSkeleton,
  AssetInfoToolSkeleton,
} from "@/modules/asset-info/AssetInfoLayout";
import {
  AssetInfoTabs,
  type AssetInfoTab,
} from "@/modules/asset-info/AssetInfoTabs";
import {
  isBookkeepingPropertyKey,
  isTechnicalPropertyKey,
  profilePropertiesForDisplay,
} from "@/modules/asset-info/propertyDisplay";
import { AssetErrorView } from "@/modules/asset-info/AssetErrorView";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { useCanonicalAssetRoute } from "@/modules/asset-info/useCanonicalAssetRoute";
import { useAssetCitations } from "@/modules/lineage/useAssetCitations";
import { EntityProfileSummary } from "./entity-info/EntityProfileSummary";
import {
  ENTITY_NOT_ON_BRANCH,
} from "./entity-info/entityBranchRoute";
import { EntityNotOnBranch } from "./entity-info/EntityNotOnBranch";
import { EntityFactTableSkeleton } from "./entity-info/EntityFactTable";
import { countEntityFacts } from "./entity-info/entityFactsModel";
import {
  ENTITY_INFO_FACET_LIMIT,
  ENTITY_INFO_RELATIONSHIP_LIMIT,
  ontologyEntityDetailPath,
} from "@/modules/network-analysis/entityDetailPaths";
import {
  relationshipTotal,
  sourcedClaimGroups,
} from "@/modules/network-analysis/entityDetailCounts";
import type { EntityDetail } from "@/modules/network-analysis/types";
import { EntityMediaSection } from "@/modules/network-analysis/EntityMediaSection";

import type { TimeSeriesPropertySummary } from "@/modules/entity-timeseries/entityTimelineUtils";
import { defineSourceText, useI18n } from "@/lib/i18n";

const LazyEntityTimeline = lazy(() =>
  import("@/modules/entity-timeseries/EntityTimeline").then((module) => ({
    default: module.EntityTimeline,
  })),
);
const LazyEntityFactTable = lazy(() =>
  import("./entity-info/EntityFactTable").then((module) => ({
    default: module.EntityFactTable,
  })),
);
const LazyEntityInfoActions = lazy(() =>
  import("@/modules/asset-info/EntityInfoActions").then((module) => ({
    default: module.EntityInfoActions,
  })),
);
const LazyEntityFacetMap = lazy(() =>
  import("./entity-info/EntityFacetMap").then((module) => ({
    default: module.EntityFacetMap,
  })),
);
const LazyEntityRelationshipsList = lazy(() =>
  import("./entity-info/EntityRelationshipsList").then((module) => ({
    default: module.EntityRelationshipsList,
  })),
);
const LazyEntitySourcesList = lazy(() =>
  import("./entity-info/EntitySourcesList").then((module) => ({
    default: module.EntitySourcesList,
  })),
);

function entityInfoDetailPath(entityId: string) {
  return ontologyEntityDetailPath(entityId, {
    relationshipLimit: ENTITY_INFO_RELATIONSHIP_LIMIT,
    facetLimit: ENTITY_INFO_FACET_LIMIT,
  });
}

/** Stable identity so a pending/failed timeline lookup doesn't rebuild the
 *  tab list on every render. */
const EMPTY_TIMESERIES: TimeSeriesPropertySummary[] = [];

export function EntityInfoPage() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const [selectedTab, setSelectedTab] = useState<{ assetId: string | undefined; id: string } | null>(null);
  const mediaState = useAssetCitations("entity", assetId);

  // Time-series values live in the source table and resolve at query time,
  // so they are absent from the entity's property bag -- the profile had no
  // way to know this entity even HAS timelines without asking. A failed
  // lookup leaves the tab hidden rather than blocking the whole profile.
  const timeseriesState = useAssetFetch<TimeSeriesPropertySummary[]>(
    assetId ? `/ontology/entities/${assetId}/timeseries` : null,
  );
  const timeseriesProperties =
    timeseriesState.status === "ready"
      ? timeseriesState.data
      : EMPTY_TIMESERIES;
  const state = useAssetFetch<EntityDetail>(
    assetId ? entityInfoDetailPath(assetId) : null,
  );
  // A merged-away or branch-copied id is answered by the visible entity; the
  // tab moves to that id and paints from this answer instead of re-reading it.
  const loaded = state.status === "ready" ? state.data : undefined;
  useCanonicalAssetRoute(
    "entities",
    projectId,
    assetId,
    loaded?.id,
    entityInfoDetailPath,
    loaded,
  );

  if (state.status === "error")
    return state.code === ENTITY_NOT_ON_BRANCH ? (
      <EntityNotOnBranch />
    ) : (
      <AssetErrorView
        projectId={projectId}
        kind="entity"
        assetId={assetId}
        message={i18nT(state.message)}
      />
    );

  // The page frame and every section that needs only the entity id render
  // while the record loads, so their reads run beside it, not after it. Both
  // branches place this one element in the same slot, so React keeps those
  // sections mounted (and their reads in flight) when the record arrives.
  const idOnlySections = (
    <>
      {projectId && assetId ? (
        <EntityMediaSection
          entityId={assetId}
          projectId={projectId}
          citations={mediaState.citations}
          surface="profile"
        />
      ) : null}
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="entity"
        assetId={assetId}
      />
    </>
  );
  if (state.status === "loading") {
    const loadingProfile = ASSET_INFO_LOADING_PROFILES.entity;
    const [profileSkeleton, ...drilldownSkeletons] = loadingProfile.sections;
    return (
      <AssetInfoLayout
        kind="entity"
        projectId={projectId}
        title=""
        loading={loadingProfile}
      >
        <AssetInfoSectionSkeleton {...profileSkeleton} />
        {idOnlySections}
        <>
          {drilldownSkeletons.map((section, index) => (
            <AssetInfoSectionSkeleton key={index} {...section} />
          ))}
        </>
      </AssetInfoLayout>
    );
  }

  const e = state.data;
  const profile = e.profile ?? null;
  const displayName = profile?.display_name || e.canonical_name;
  const displaySummary = profile?.summary || e.context_summary;
  // Only bookkeeping names drop here: an id-like name the type declares or a
  // source asserted is still the record's own fact (the fact model decides).
  const profileProperties = profilePropertiesForDisplay(
    profile?.properties ?? e.properties,
  );

  const allProfileClaimGroups = sourcedClaimGroups(e).filter(
    (claim) => !isBookkeepingPropertyKey(claim.property_name),
  );
  // The profile caps the groups it stores; say so rather than ending the
  // list with no explanation, as the facet map does.
  const claimsAreCapped =
    (profile?.provenance_summary as { claim_groups_complete?: boolean } | undefined)
      ?.claim_groups_complete === false;
  const propertyProvenance = e.property_provenance;

  const hasProperties = Object.keys(profileProperties).length > 0;
  const factCount = countEntityFacts(
    profileProperties,
    allProfileClaimGroups,
    isTechnicalPropertyKey,
  );
  const totalRelationships = relationshipTotal(e);
  const facetMap = e.facet_map;
  const rawDrilldownTabs: Array<AssetInfoTab | null> = [
    hasProperties || allProfileClaimGroups.length > 0
      ? {
          id: "facts",
          label: i18nT("Facts"),
          count: factCount,
          content: (
            <>
              <Suspense fallback={<EntityFactTableSkeleton />}>
                <LazyEntityFactTable
                  projectId={projectId}
                  entityId={e.id}
                  entityType={e.entity_type}
                  properties={profileProperties}
                  claims={allProfileClaimGroups}
                  provenance={propertyProvenance}
                  citations={mediaState.citations}
                  onSaved={() => state.refetch()}
                />
              </Suspense>
              {claimsAreCapped ? (
                <p className="pt-2 text-xs text-muted-foreground">
                  {i18nT(
                    "This view is capped; this entity has more claims than the profile keeps.",
                  )}
                </p>
              ) : null}
            </>
          ),
        }
      : null,
    facetMap && facetMap.total_facets > 0
      ? {
          id: "facets",
          label: i18nT("Facet map"),
          count: facetMap.total_facets,
          content: (
            <Suspense fallback={<AssetInfoToolSkeleton compact rows={5} />}>
              <LazyEntityFacetMap projectId={projectId} facetMap={facetMap} />
            </Suspense>
          ),
        }
      : null,
    totalRelationships > 0
      ? {
          id: "relationships",
          label: i18nT("Relationships"),
          count: e.relationships_window?.has_more ? undefined : groupRelationshipRows(e.relationships, projectId).size,
          content: (
            <Suspense fallback={<AssetInfoToolSkeleton compact rows={4} />}>
              <LazyEntityRelationshipsList
                projectId={projectId}
                entityId={e.id}
                currentEntityName={displayName}
                relationships={e.relationships}
                total={totalRelationships}
                consumed={ENTITY_INFO_RELATIONSHIP_LIMIT}
                hasMore={e.relationships_window?.has_more ?? false}
                onSaved={() => state.refetch()}
              />
            </Suspense>
          ),
        }
      : null,
    timeseriesProperties.length > 0
      ? {
          id: "timeline",
          label: i18nT("Timeline"),
          count: timeseriesProperties.length,
          content: (
            <Suspense fallback={<AssetInfoToolSkeleton rows={4} />}>
              <LazyEntityTimeline
                entityId={assetId ?? ""}
                projectId={projectId ?? null}
                properties={timeseriesProperties}
                citations={mediaState.citations}
                onChanged={() => timeseriesState.refetch()}
              />
            </Suspense>
          ),
        }
      : null,
    (e.sources?.length ?? 0) > 0
      ? {
          id: "sources",
          label: i18nT("Sources"),
          count: e.sources?.length,
          content: (
            <Suspense fallback={<AssetInfoToolSkeleton compact rows={4} />}>
              <LazyEntitySourcesList sources={e.sources ?? []} />
            </Suspense>
          ),
        }
      : null,
  ];
  const drilldownTabs = rawDrilldownTabs.filter(
    (tab): tab is AssetInfoTab => tab !== null,
  );

  return (
    <AssetInfoLayout
      kind="entity"
      projectId={projectId}
      title={displayName}
      actions={
        <LazyEntityInfoActions
          assetId={assetId}
          currentName={displayName}
          currentEntityType={e.entity_type}
          currentMentionCount={e.mention_count}
          projectId={projectId}
          onMerged={(keeperEntityId) => {
            if (keeperEntityId !== assetId && projectId) {
              navigate(`/projects/${projectId}/entities/${keeperEntityId}`);
              return;
            }
            void state.refetch();
          }}
          onRenamed={() => state.refetch()}
          onLinked={() => state.refetch()}
        />
      }
    >
      <EntityProfileSummary
        entity={e}
        displaySummary={displaySummary}
        profile={profile}
        profileProperties={profileProperties}
        projectId={projectId}
        propertyProvenance={propertyProvenance}
        onSaved={() => state.refetch()}
      />
      {idOnlySections}
      <AssetInfoTabs
        key={assetId}
        selectedId={selectedTab?.assetId === assetId ? selectedTab?.id : undefined}
        onSelect={(id) => setSelectedTab({ assetId, id })}
        label={defineSourceText("Entity drilldown")}
        tabs={drilldownTabs}
        className="xl:col-span-2"
        panelClassName="min-h-[calc(100dvh-10rem)]"
      />
    </AssetInfoLayout>
  );
}
