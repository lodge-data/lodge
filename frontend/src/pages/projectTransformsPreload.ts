import {
  fetchProjectTransforms,
  type TransformSummary,
} from "@/modules/transforms/api";

export const TRANSFORMS_PAGE_SIZE = 100;

const PRELOAD_TTL_MS = 15_000;

const transformsFirstPageCache = new Map<
  string,
  { expiresAt: number; promise: Promise<TransformSummary[]> }
>();

function transformCacheKey(projectId: string, includeArchived: boolean) {
  return `${projectId}:${includeArchived ? "archived" : "active"}`;
}

export function preloadProjectTransforms(
  projectId: string,
  includeArchived = false,
): Promise<TransformSummary[]> {
  const key = transformCacheKey(projectId, includeArchived);
  const cached = transformsFirstPageCache.get(key);
  if (cached && cached.expiresAt > Date.now()) return cached.promise;
  if (cached) transformsFirstPageCache.delete(key);
  const promise = fetchProjectTransforms(projectId, {
    includeArchived,
    includeSource: false,
    limit: TRANSFORMS_PAGE_SIZE,
    offset: 0,
  }).catch((error) => {
    transformsFirstPageCache.delete(key);
    throw error;
  });
  transformsFirstPageCache.set(key, {
    expiresAt: Date.now() + PRELOAD_TTL_MS,
    promise,
  });
  return promise;
}
