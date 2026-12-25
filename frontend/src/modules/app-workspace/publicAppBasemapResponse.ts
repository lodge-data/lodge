/** Translate only this publication's rewritten basemap URLs back into the
 * embedded pane's project paths. The pane audits them before MapLibre loads
 * anything; subsequent requests still travel through the public route table. */
export async function publicAppBasemapResponse(
  response: Response,
  requestPath: string,
  publicationPrefix: string | undefined,
): Promise<Response> {
  const match = /^\/network\/basemap\/([^/]+)\/([^/]+)\/([^/]+)\/(style|tilejson)\//.exec(requestPath);
  if (!publicationPrefix || !match || !response.ok ||
      !response.headers.get("content-type")?.includes("application/json")) return response;
  const [, project, style, source] = match;
  const from = `${publicationPrefix}/network/basemap/${style}/${source}/`;
  const to = `/api/network/basemap/${project}/${style}/${source}/`;
  const url = (value: unknown): unknown =>
    typeof value === "string" && value.startsWith(from)
      ? to + value.slice(from.length) : value;
  const urls = (value: unknown): unknown => Array.isArray(value) ? value.map(url) : value;
  const body = await response.json() as Record<string, unknown>;
  const resource = (value: unknown) => {
    if (!value || typeof value !== "object" || Array.isArray(value)) return value;
    const record = value as Record<string, unknown>;
    return {
      ...record,
      ...(record.url !== undefined ? { url: url(record.url) } : {}),
      ...(record.tiles !== undefined ? { tiles: urls(record.tiles) } : {}),
      ...(record.urls !== undefined ? { urls: urls(record.urls) } : {}),
    };
  };
  const normalized = {
    ...body,
    ...(body.tiles !== undefined ? { tiles: urls(body.tiles) } : {}),
    ...(body.glyphs !== undefined ? { glyphs: url(body.glyphs) } : {}),
    ...(body.sprite !== undefined ? { sprite: Array.isArray(body.sprite)
      ? body.sprite.map(resource) : url(body.sprite) } : {}),
    ...(body.sources && typeof body.sources === "object" ? {
      sources: Object.fromEntries(Object.entries(body.sources).map(([key, value]) => [key, resource(value)])),
    } : {}),
  };
  const headers = new Headers(response.headers);
  headers.delete("content-length");
  headers.delete("content-encoding");
  return new Response(JSON.stringify(normalized), { status: response.status, headers });
}
