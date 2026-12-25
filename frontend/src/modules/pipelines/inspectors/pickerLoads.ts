import {
  fetchModels,
  fetchModelTables,
  fetchVerifiedModelVersions,
  type ModelAsset,
  type ModelVersion,
} from "@/modules/models/api";

const inFlight = new Map<string, Promise<unknown>>();

/** Run `load` once for every caller that asks for `key` while it is still
 *  loading, so sibling pickers reading the same list share one request. */
function sharedLoad<T>(key: string, load: () => Promise<T>): Promise<T> {
  const pending = inFlight.get(key);
  if (pending) return pending as Promise<T>;
  const started = load().finally(() => inFlight.delete(key));
  inFlight.set(key, started);
  return started;
}

/** The project's tables. */
export function loadProjectTables(projectId: string) {
  return sharedLoad(`tables:${projectId}`, () =>
    fetchModelTables(projectId, { includeColumns: false }),
  );
}

export interface ProjectModelVersion {
  model: ModelAsset;
  version: ModelVersion;
}

/** Every version of every model in the project. */
export function loadProjectVersions(projectId: string): Promise<ProjectModelVersion[]> {
  return sharedLoad(`model-versions:${projectId}`, async () => {
    const models = await fetchModels(projectId);
    const perModel = await Promise.all(
      models.map(async (model) =>
        (await fetchVerifiedModelVersions(model.id)).map((version) => ({ model, version })),
      ),
    );
    return perModel.flat();
  });
}
