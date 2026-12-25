import { useCallback } from "react";
import { useNodeCardIntent } from "../nodeCardIntent";
import { geoContextTarget } from "./geoContextTarget";
import type { GeoScene } from "./geoScene";
import type { GeoPointerInfo } from "./drawing/types";

/** Use the scene's type so fields and the full brief can prepare together. */
export function useGeoCardHover(
  scene: GeoScene | null,
  drawingHover?: (info: GeoPointerInfo) => void,
) {
  const intent = useNodeCardIntent();
  return useCallback((info: GeoPointerInfo, zoneEntityId: string | null = null) => {
    drawingHover?.(info);
    const target = geoContextTarget(info, scene);
    // A deck mark first; otherwise the MapLibre zone under the pointer, which
    // deck cannot see. Both prepare the card the same way.
    const entityId = target?.kind === "entity" ? target.entityId : zoneEntityId;
    if (!entityId) {
      intent(null);
      return;
    }
    const index = scene?.getNodeIndexById(entityId);
    const type = index === undefined ? undefined : scene?.getNodeEntityType(index);
    intent(entityId, type || undefined);
  }, [drawingHover, intent, scene]);
}
