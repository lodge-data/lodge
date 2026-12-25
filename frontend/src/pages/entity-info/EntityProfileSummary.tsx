import { useState } from "react";

import { groupRelationshipRows } from "./entityRelationshipsListModel";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import type { EntityDetail } from "@/modules/network-analysis/types";
import { sourcedClaimGroups } from "@/modules/network-analysis/entityDetailCounts";
import { AssetAvatarControl } from "@/modules/workspace/AssetAvatarControl";
import { avatarUrlFor } from "@/modules/workspace/avatarApi";
import { entityTypeMarkIcon } from "@/modules/admin/entityTypes/entityTypeMarkIcon";
import { PropertyProvenanceButton } from "@/modules/network-analysis/PropertyProvenanceButton";
import {
  defineSourceText,
  defineText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { EntityProfileFieldEditor } from "./EntityProfileFieldEditor";
import { readableLabel } from "./entityFactsModel";
import {
  propertyLocks,
  propertyWaiting,
  usePropertySources,
  useSavedWithSources,
} from "./usePropertyLocks";
import { WaitingFieldNote } from "./WaitingFieldNote";

const ALIAS_PREVIEW_COUNT = 6;

export function EntityProfileSummary({
  entity,
  displaySummary,
  profile,
  profileProperties,
  projectId,
  propertyProvenance,
  onSaved,
}: {
  entity: EntityDetail;
  displaySummary: string | null | undefined;
  profile: EntityDetail["profile"];
  profileProperties: unknown;
  projectId: string | undefined;
  propertyProvenance: EntityDetail["property_provenance"] | undefined;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const sourcesState = usePropertySources(entity.id);
  const locks = propertyLocks(sourcesState);
  const waiting = propertyWaiting(sourcesState);
  const savedWithSources = useSavedWithSources(sourcesState, onSaved);
  const [showAllAliases, setShowAllAliases] = useState(false);
  // The serve URL is derived from the entity reference, so no extra fetch is
  // needed: point at it and fall back to the kind mark if there is no picture.
  const [avatarUrl, setAvatarUrl] = useState<string | null>(() =>
    avatarUrlFor("entity", entity.id),
  );
  const facts = profileFacts(entity, profileProperties, projectId);
  const provenance = profile?.provenance_summary;
  const displayName = profile?.display_name || entity.canonical_name;
  const EntityTypeMark = entityTypeMarkIcon(
    entity.entity_type_icon,
    entity.entity_type_color,
  );
  const aliasSet = new Set<string>();
  const visibleAliases = [
    ...entity.aliases,
    ...(entity.merged_member_names ?? []),
  ].filter((alias) => {
    const key = alias.toLowerCase();
    if (key === displayName.toLowerCase() || aliasSet.has(key)) return false;
    aliasSet.add(key);
    return true;
  });

  return (
    <AssetInfoSection
      title={i18nT("Profile")}
      className="xl:col-span-2 rounded-lg border border-border bg-background p-3 pt-3"
      contentClassName="max-h-none overflow-visible pr-0"
    >
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(16rem,0.36fr)]">
        <div className="min-w-0">
          <div className="mb-3 flex min-w-0 items-start gap-4">
            <AssetAvatarControl
              assetKind="entity"
              assetId={entity.id}
              avatarUrl={avatarUrl}
              Icon={EntityTypeMark}
              name={displayName}
              size={76}
              onChange={setAvatarUrl}
              className="shrink-0 flex-col items-start gap-2"
            />
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 items-center gap-1">
                <h2 className="min-w-0 truncate text-2xl font-semibold tracking-normal">
                  {displayName}
                </h2>
                <EntityProfileFieldEditor
                  entityId={entity.id}
                  field={{ kind: "display_name", value: displayName }}
                  onSaved={onSaved}
                  className="shrink-0"
                />
              </div>
              <div className="mt-0.5 text-xs text-muted-foreground">
                {entity.entity_type}
              </div>
              <div className="mt-2 flex min-w-0 items-start gap-1">
                {displaySummary ? (
                  <p className="max-w-5xl flex-1 text-sm leading-6 text-foreground/90">
                    {displaySummary}
                  </p>
                ) : (
                  <p className="flex-1 text-sm text-muted-foreground">
                    {i18nT(
                      "No readable summary has been recorded for this entity yet.",
                    )}
                  </p>
                )}
                <EntityProfileFieldEditor
                  entityId={entity.id}
                  field={{ kind: "summary", value: displaySummary ?? "" }}
                  onSaved={onSaved}
                  className="shrink-0"
                />
              </div>
              {projectId && propertyProvenance?.context_summary ? (
                <PropertyProvenanceButton
                  projectId={projectId}
                  entityId={entity.id}
                  propertyName="context_summary"
                  summary={propertyProvenance.context_summary}
                />
              ) : null}
            </div>
          </div>
          <div className="mt-3 flex min-w-0 items-start gap-1">
            <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">
              {visibleAliases.length > 0 ? (
                <>
                  {(showAllAliases
                    ? visibleAliases
                    : visibleAliases.slice(0, ALIAS_PREVIEW_COUNT)
                  ).map((alias) => (
                    <span
                      key={alias}
                      className="rounded-md border border-border bg-muted/30 px-2 py-1 text-xs"
                    >
                      {alias}
                    </span>
                  ))}
                  {visibleAliases.length > ALIAS_PREVIEW_COUNT ? (
                    <button
                      type="button"
                      onClick={() => setShowAllAliases((open) => !open)}
                      className="rounded-md border border-border bg-muted/30 px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground"
                    >
                      {showAllAliases
                        ? i18nT("Show fewer")
                        : i18nT("+{value0} aliases", {
                            value0: visibleAliases.length - ALIAS_PREVIEW_COUNT,
                          })}
                    </button>
                  ) : null}
                </>
              ) : (
                <span className="text-xs text-muted-foreground">
                  {i18nT("No aliases")}
                </span>
              )}
            </div>
            <EntityProfileFieldEditor
              entityId={entity.id}
              field={{ kind: "aliases", value: entity.aliases }}
              onSaved={onSaved}
              className="shrink-0"
            />
            {projectId && propertyProvenance?.aliases ? (
              <PropertyProvenanceButton
                projectId={projectId}
                entityId={entity.id}
                propertyName="aliases"
                summary={propertyProvenance.aliases}
              />
            ) : null}
          </div>
          {facts.length > 0 ? (
            <dl className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {facts.map((fact) => (
                <div
                  key={i18nT(fact.label)}
                  className="min-w-0 border-l border-border/80 px-3 py-1"
                >
                  <dt className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
                    {i18nT(fact.label)}
                  </dt>
                  <dd className="mt-0.5 flex min-w-0 items-center gap-1 text-sm font-semibold leading-5">
                    <span className="min-w-0 truncate" title={fact.value}>
                      {fact.value}
                    </span>
                    {fact.propertyName ? (
                      <EntityProfileFieldEditor
                        entityId={entity.id}
                        field={{
                          kind: "property",
                          name: fact.propertyName,
                          value: fact.rawValue,
                        }}
                        onSaved={savedWithSources}
                        className="shrink-0"
                        projectId={projectId}
                        lockedReason={locks[fact.propertyName]}
                      />
                    ) : null}
                    {fact.propertyName ? (
                      <WaitingFieldNote places={waiting[fact.propertyName]} />
                    ) : null}
                  </dd>
                </div>
              ))}
            </dl>
          ) : null}
        </div>
        <dl className="grid grid-cols-2 gap-x-2 gap-y-3 self-start">
          <ProfileStat
            label={defineSourceText("Resolution")}
            value={entity.resolution_state ?? defineSourceText("unknown")}
            tooltip={resolutionStateTooltip(entity.resolution_state)}
            tone={resolutionStateTone(entity.resolution_state)}
          />
          <ProfileStat
            label={defineSourceText("Freshness")}
            value={profile?.freshness.status ?? defineSourceText("unknown")}
            tooltip={defineSourceText(
              "Whether this profile reflects the latest known source data.",
            )}
            tone={freshnessTone(profile?.freshness.status)}
          />
          <ProfileStat
            label={defineSourceText("Claims")}
            value={sourcedClaimGroups(entity).length.toLocaleString(
              getActiveLocale(),
            )}
            tooltip={defineSourceText(
              "Number of sourced assertions used to build this profile.",
            )}
            tone="blue"
          />
          <ProfileStat
            label={defineSourceText("Evidence")}
            value={(provenance?.evidence_count ?? 0).toLocaleString(
              getActiveLocale(),
            )}
            tooltip={defineSourceText(
              "Number of recorded evidence records supporting the profile claims.",
            )}
            tone={(provenance?.evidence_count ?? 0) > 0 ? "green" : "amber"}
          />
          <ProfileStat
            label={defineSourceText("Conflicts")}
            value={(provenance?.conflict_count ?? 0).toLocaleString(
              getActiveLocale(),
            )}
            tooltip={defineSourceText(
              "Number of profile claims with conflicting source values.",
            )}
            tone={(provenance?.conflict_count ?? 0) > 0 ? "red" : "green"}
          />
        </dl>
      </div>
    </AssetInfoSection>
  );
}

function ProfileStat({
  label,
  value,
  tooltip,
}: {
  label: LocalizedText;
  value: string;
  tooltip: LocalizedText;
  tone: "green" | "blue" | "amber" | "red" | "neutral";
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      tabIndex={0}
      title={i18nT(tooltip)}
      aria-label={i18nT("{value0}: {value1}. {value2}", {
        value0: i18nT(label),
        value1: value,
        value2: i18nT(tooltip),
      })}
      className="group relative min-w-0 cursor-help border-l border-border/80 px-3 py-1 text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <dt className="truncate text-caption font-medium text-muted-foreground">
        {i18nT(label)}
      </dt>
      <dd className="mt-0.5 truncate font-mono text-sm font-semibold leading-5">
        {value}
      </dd>
      <span className="pointer-events-none absolute left-0 top-[calc(100%+0.35rem)] z-50 hidden w-max max-w-[280px] rounded-md border border-border bg-popover px-2 py-1 text-left text-xs text-popover-foreground shadow-md group-hover:block group-focus:block">
        {i18nT(tooltip)}
      </span>
    </div>
  );
}

function profileFacts(
  entity: EntityDetail,
  profileProperties: unknown,
  projectId?: string,
): Array<{
  label: LocalizedText;
  value: string;
  propertyName?: string;
  rawValue?: unknown;
}> {
  const properties =
    profileProperties && typeof profileProperties === "object"
      ? (profileProperties as Record<string, unknown>)
      : {};
  const keys = [
    "work_title",
    "author_position",
    "institution_name",
    "publication_year",
    "title_name",
    "venue_source",
    "source_family",
  ];
  const facts = keys
    .filter((key) => key in properties)
    .map((key) => ({
      label: readableLabel(key),
      value: readableValue(properties[key]),
      propertyName: key,
      rawValue: properties[key],
    }))
    .filter((fact) => fact.value.length > 0)
    .slice(0, 4);
  if (facts.length > 0) return facts;
  return [
    { label: defineText("Type"), value: entity.entity_type },
    {
      label: defineText("Mentions"),
      value: entity.mention_count.toLocaleString(getActiveLocale()),
    },
    {
      label: defineText("Relationships"),
      value: relationshipCountLabel(entity, projectId),
    },
  ];
}

function relationshipCountLabel(
  entity: EntityDetail,
  projectId?: string,
): string {
  const window = entity.relationships_window;
  const count = groupRelationshipRows(entity.relationships, projectId).size;
  return `${count.toLocaleString(getActiveLocale())}${window?.has_more ? "+" : ""}`;
}

function readableValue(value: unknown): string {
  if (value == null) return "";
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  if (Array.isArray(value)) {
    return defineSourceText("{count, plural, one {# item} other {# items}}", {
      count: value.length,
    });
  }
  return "Recorded";
}

function resolutionStateTone(
  state: EntityDetail["resolution_state"],
): "green" | "blue" | "amber" | "red" | "neutral" {
  if (state === "resolved") return "green";
  if (state === "pending") return "amber";
  return "neutral";
}

function resolutionStateTooltip(
  state: EntityDetail["resolution_state"],
): string {
  if (state === "resolved") {
    return (
      defineSourceText(
        "Duplicate resolution has covered this entity. Remaining ",
      ) +
      defineSourceText(
        "look-alikes were deliberately kept or are queued for review.",
      )
    );
  }
  if (state === "pending") {
    return (
      defineSourceText(
        "This entity has not been through a duplicate-resolution pass ",
      ) +
      defineSourceText(
        "yet, so duplicates of it are expected until the next run.",
      )
    );
  }
  if (state === "ungoverned") {
    return (
      defineSourceText(
        "No resolution contract covers this entity type, so duplicates ",
      ) + defineSourceText("of it are never merged automatically.")
    );
  }
  return defineSourceText("Resolution coverage for this entity is unknown.");
}

function freshnessTone(
  status: string | null | undefined,
): "green" | "blue" | "amber" | "red" | "neutral" {
  if (!status) return "neutral";
  const normalized = status.toLowerCase();
  if (normalized === "fresh") return "green";
  if (normalized === "recent") return "blue";
  if (normalized === "stale") return "amber";
  if (normalized === "failed") return "red";
  return "neutral";
}
