import { useMemo } from "react";

import { useI18n } from "@/lib/i18n";
import type { EntityDetail } from "../entity-types";
import type { SpatialCoverageProjection } from "./spatialCoverage";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { spatialContextStatus } from "./spatialContextStatusModel";

export function SpatialContextStatus({
  visible,
  placements,
  selectedEntityId,
  selectedEntity,
  selectionLoading,
  coverage,
  coverageCounts,
}: {
  visible: boolean;
  placements: readonly SpatialEntityPlacement[];
  selectedEntityId: string | null;
  selectedEntity: EntityDetail | null;
  selectionLoading: boolean;
  coverage: SpatialCoverageProjection | null;
  coverageCounts: { free: number; occupied: number; uncertain: number } | null;
}) {
  const { t: i18nT } = useI18n();
  const status = useMemo(
    () =>
      spatialContextStatus({
        placements,
        selectedEntityId,
        selectedEntity,
        selectionLoading,
        coverage,
        coverageCounts,
      }),
    [
      coverage,
      coverageCounts,
      placements,
      selectedEntity,
      selectedEntityId,
      selectionLoading,
    ],
  );
  if (!visible) return null;
  const content =
    status.kind === "selection"
      ? status.loading
        ? i18nT("{value0} · Loading dependencies…", { value0: status.name })
        : i18nT(
            "{value0} · {value1} · {value2} dependencies · {value3} links",
            {
              value0: status.name,
              value1: status.assuranceLabel,
              value2: status.placedDependencyCount,
              value3: status.governedRelationshipCount,
            },
          )
      : status.kind === "coverage"
        ? i18nT(
            "Mapped {value0} · Blocked {value1} · Uncertain {value2} · Unexplored edges {value3} · {value4} cm detail",
            {
              value0: status.free,
              value1: status.occupied,
              value2: status.uncertain,
              value3: status.frontierCount,
              value4: status.resolutionCentimetres,
            },
          )
        : i18nT(
            "{value0} governed objects · Pick a part to inspect dependencies",
            { value0: status.governedObjectCount },
          );
  return (
    <div className="pointer-events-none absolute left-2 top-2 z-10 max-w-[calc(100%-1rem)] truncate rounded-sm bg-slate-950/80 px-2 py-1 text-caption text-slate-200 shadow-sm backdrop-blur-sm">
      {content}
    </div>
  );
}
