/**
 * Whether this document has an origin it can name.
 *
 * A frame sandboxed without ``allow-same-origin`` serialises its origin as the
 * string "null" -- not the null value, and not an empty string. Sandbox flags
 * propagate into nested browsing contexts and a child's own ``sandbox``
 * attribute can only add restrictions, so a document below a sandboxed frame
 * cannot get an origin back.
 *
 * Two places care, for unrelated reasons: a cache cannot be keyed by an origin
 * that does not exist, and a worker script may only be loaded from a
 * same-origin, ``blob:`` or ``data:`` URL.
 *
 * NOT the same question as ``documentOrigin()`` in ``network-analysis/geo``.
 * That reports the embed HOST's real origin when one was handed in, which is
 * right for addressing Lodge's API and wrong here: it answers "https://..."
 * for the very frame that has no origin of its own.
 */
export function hasOpaqueOrigin(): boolean {
  try {
    return globalThis.location?.origin === "null" || globalThis.origin === "null";
  } catch {
    // Reading `origin` can itself throw in some embedded contexts, and a
    // context that cannot answer the question is one that has no origin.
    return true;
  }
}
