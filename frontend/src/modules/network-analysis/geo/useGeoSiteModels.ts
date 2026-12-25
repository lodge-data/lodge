import { useCallback, useEffect, useMemo, useState } from "react";
import type { Layer } from "@deck.gl/core";

import { BASE_URL, apiFetch } from "@/api/client";
import type { GeoTheme } from "./geoBasemap";
import { createProjectSiteModelLayer } from "./geoSiteModelLayer";
import { defineSourceText } from "@/lib/i18n";


export interface GeoSiteModel {
  id: string;
  project_branch_id: string | null;
  facility_entity_id: string;
  source_file_id: string;
  name: string;
  version: number;
  source_format: "3d-tiles" | "glb";
  status: "queued" | "validating" | "ready" | "failed" | "cancelled";
  progress: { stage?: string; completed?: number; total?: number };
  error: string | null;
  active: boolean;
  root_url: string | null;
  asset_source_model_id: string | null;
  copyright: string | null;
}

export const GEO_SITE_MODELS_CHANGED_EVENT = "lodge:geo-site-models-changed";

export function useGeoSiteModels(projectId: string, theme: GeoTheme) {
  const [models, setModels] = useState<GeoSiteModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await apiFetch<{ models: GeoSiteModel[] }>(
        `/network/site-models/${encodeURIComponent(projectId)}`,
      );
      setModels(response.models);
      setError(null);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : defineSourceText("Could not load site models"),
      );
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    const handleChanged = () => void refresh();
    window.addEventListener(GEO_SITE_MODELS_CHANGED_EVENT, handleChanged);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(GEO_SITE_MODELS_CHANGED_EVENT, handleChanged);
    };
  }, [refresh]);

  useEffect(() => {
    if (
      !models.some(
        (model) => model.status === "queued" || model.status === "validating",
      )
    ) {
      return;
    }
    const timer = window.setInterval(() => void refresh(), 1_500);
    return () => window.clearInterval(timer);
  }, [models, refresh]);

  const layers = useMemo(
    () =>
      models
        .filter(
          (model) =>
            model.source_format === "3d-tiles" &&
            model.active &&
            model.status === "ready" &&
            model.root_url,
        )
        .map((model) =>
          createProjectSiteModelLayer({
            id: model.id,
            url: `${BASE_URL}${model.root_url!}`,
            theme,
          }),
        ) as Layer[],
    [models, theme],
  );

  return { models, layers, loading, error, refresh };
}
