import { PropertyCitationPills } from "@/modules/lineage/PropertyCitationPills";
import { PropertyProvenanceButton } from "./PropertyProvenanceButton";
import { formatReferenceFactValue, humanize } from "./entityDetailFacts";
import type { Citation } from "@/modules/lineage/api";
import type { EntityDetail } from "./types";
import { lodgeRefIfValid } from "../../../../sdks/typescript/src/value_refs";

export function EntityFactRows({
  facts,
  entity,
  projectId,
  citationsByProperty,
  formatValue: formatValueProp,
  formatLabel: formatLabelProp,
}: {
  facts: readonly [string, unknown][];
  entity: EntityDetail;
  projectId: string | null;
  citationsByProperty: ReadonlyMap<string, Citation[]> | null;
  formatValue?: (key: string, value: unknown) => string;
  formatLabel?: (key: string) => string;
}) {
  if (facts.length === 0) return null;
  const formatValue = formatValueProp ?? formatReferenceFactValue;
  const formatLabel = formatLabelProp ?? humanize;
  return (
    <dl className="divide-y divide-border/70 border-y border-border/70">
      {facts.map(([key, value]) => {
        const matching =
          projectId && citationsByProperty
            ? citationsByProperty.get(key.toLowerCase())
            : null;
        const propertyProvenance = projectId
          ? entity.property_provenance?.[key]
          : null;
        return (
          <div
            key={key}
            className="grid min-w-0 grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 py-2"
          >
            <dt className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
              {formatLabel(key)}
            </dt>
            <dd className="min-w-0">
              {/* Tagged like an app value: right-click opens the value
                  source menu (source row, lineage, why this value). */}
              <div
                {...lodgeRefIfValid(entity.id, key)}
                className="max-h-20 overflow-y-auto break-words text-xs leading-5 text-foreground"
              >
                {formatValue(key, value)}
              </div>
              {projectId && matching && matching.length > 0 ? (
                <div className="mt-1.5">
                  <PropertyCitationPills
                    citations={matching}
                    projectId={projectId}
                    attachedAsset={{ kind: "entity", id: entity.id }}
                  />
                </div>
              ) : null}
              {propertyProvenance ? (
                <div className="mt-1.5">
                  <PropertyProvenanceButton
                    projectId={projectId}
                    entityId={entity.id}
                    propertyName={key}
                    summary={propertyProvenance}
                  />
                </div>
              ) : null}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}
