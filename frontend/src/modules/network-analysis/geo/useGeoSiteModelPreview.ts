import { useCallback, useState } from "react";

import { apiFetch } from "@/api/client";
import { showErrorToast } from "@/lib/toastBus";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { geoNodeLngLat } from "./geoCoordinates";
import type { GeoSiteModelPreview } from "./GeoSiteModelDialog";
import type { GeoSiteModel } from "./useGeoSiteModels";

export function useGeoSiteModelPreview(
  projectId: string | null,
  graph: PackedNetworkBinaryGraph | null,
) {
  const [preview, setPreview] = useState<GeoSiteModelPreview | null>(null);

  const open = useCallback(
    async (entityId: string) => {
      if (!projectId || !graph) return;
      try {
        const response = await apiFetch<{ models: GeoSiteModel[] }>(
          `/network/site-models/${encodeURIComponent(projectId)}`,
        );
        const model = response.models
          .filter(
            (candidate) =>
              candidate.facility_entity_id === entityId &&
              candidate.status === "ready" &&
              candidate.root_url !== null,
          )
          .sort((left, right) => right.version - left.version)[0];
        if (!model) {
          showErrorToast("No validated 3D data is attached to this object");
          return;
        }
        const index = graph.nodeIndexOf(entityId);
        if (index == null) {
          showErrorToast("This object's map location is unavailable");
          return;
        }
        const [longitude, latitude] = geoNodeLngLat(graph, index);
        setPreview({ model, longitude, latitude });
      } catch (error) {
        showErrorToast(
          error instanceof Error ? error.message : "Could not show 3D data",
        );
      }
    },
    [graph, projectId],
  );

  return { preview, open, close: () => setPreview(null) };
}
