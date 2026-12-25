import { useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { useI18n } from "@/lib/i18n";

export function useSaveSpatialDraftRevision({
  model,
  hasBranch,
  changedCount,
  placements,
  refresh,
  onSaved,
}: {
  model: GeoSiteModel | null | undefined;
  hasBranch: boolean;
  changedCount: number;
  placements: readonly SpatialEntityPlacement[];
  refresh: () => Promise<unknown>;
  onSaved: (modelId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [saving, setSaving] = useState(false);

  async function save() {
    if (!model || !hasBranch || changedCount === 0) return;
    const boxes = placements.filter(
      (placement) => placement.geometry.kind === "box",
    );
    if (boxes.length !== placements.length) {
      toast.error(
        i18nT(
          "GLB entity geometry cannot be resized in the parametric editor yet",
        ),
      );
      return;
    }
    setSaving(true);
    try {
      const revision = await apiFetch<{ id: string; version: number }>(
        `/network/site-models/${encodeURIComponent(model.id)}/reconstruction-revisions`,
        {
          method: "POST",
          body: JSON.stringify({
            revision_name: `${model.name} reconstruction edit`,
            entities: boxes.map((placement) => ({
              entity_id: placement.entity_id,
              name: placement.canonical_name,
              position_m: placement.position,
              dimensions_m:
                placement.geometry.kind === "box"
                  ? placement.geometry.dimensions_m
                  : undefined,
              orientation_degrees: placement.orientation_degrees,
              confidence: placement.confidence ?? 0.5,
              evidence: `Manual branch edit against source spatial model ${model.id}.`,
            })),
          }),
        },
      );
      await refresh();
      onSaved(revision.id);
      toast.success(
        i18nT("Saved reconstruction revision v{value0}", {
          value0: revision.version,
        }),
      );
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Could not save reconstruction revision"),
      );
    } finally {
      setSaving(false);
    }
  }

  return { saving, save };
}
