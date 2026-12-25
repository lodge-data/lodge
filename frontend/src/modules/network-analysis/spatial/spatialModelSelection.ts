import type { GeoSiteModel } from "../geo/useGeoSiteModels";

export function chooseDefaultSpatialModel(
  models: readonly GeoSiteModel[],
): GeoSiteModel | null {
  return (
    models.find(
      (model) =>
        model.project_branch_id !== null && model.active && model.status === "ready",
    ) ??
    models.find((model) => model.active && model.status === "ready") ??
    models.find((model) => model.status === "ready") ??
    null
  );
}

export function chooseObservedSpatialModel(
  models: readonly GeoSiteModel[],
  reconstruction: GeoSiteModel | null,
): GeoSiteModel | null {
  if (!reconstruction) return chooseDefaultSpatialModel(models);
  const declaredSource = reconstruction.asset_source_model_id;
  if (declaredSource) {
    const source = models.find((model) => model.id === declaredSource);
    if (source?.status === "ready") return source;
  }
  return (
    models.find(
      (model) =>
        model.project_branch_id === null &&
        model.status === "ready" &&
        model.facility_entity_id === reconstruction.facility_entity_id &&
        model.source_file_id === reconstruction.source_file_id,
    ) ?? reconstruction
  );
}
