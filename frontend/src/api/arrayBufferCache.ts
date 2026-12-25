import { hasOpaqueOrigin } from "@/lib/opaqueOrigin";

const CACHE_NAME = "lodge-api-array-buffer-v1";

export function arrayBufferCacheRequest(
  baseUrl: string,
  path: string,
  environmentId: string,
): Request | null {
  // A sandboxed frame cannot key a cache by an origin it does not have.
  if (hasOpaqueOrigin()) return null;
  const separator = path.includes("?") ? "&" : "?";
  const cachePath = `${path}${separator}__lodge_cache_environment=${encodeURIComponent(environmentId)}`;
  return new Request(`${window.location.origin}${baseUrl}${cachePath}`, {
    credentials: "include",
  });
}

export async function cachedArrayBufferResponse(
  request: Request | null,
): Promise<Response | null> {
  if (!request || !("caches" in window)) return null;
  try {
    const cache = await caches.open(CACHE_NAME);
    return (await cache.match(request)) ?? null;
  } catch {
    return null;
  }
}

export async function storeArrayBufferResponse(
  request: Request | null,
  response: Response,
): Promise<void> {
  if (!request || !("caches" in window)) return;
  try {
    const cache = await caches.open(CACHE_NAME);
    await cache.put(request, response);
  } catch {
    // Cache API storage is an opportunistic startup optimization.
  }
}
