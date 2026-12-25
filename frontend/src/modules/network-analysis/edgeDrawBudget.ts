/** Sample the loaded edge array, whose stable ranks need not be dense ordinals.
 * A zero stride suppresses unprotected edges; one draws every loaded edge. */
export function edgeSampleStride(count: number, limit?: number | null): number {
  if (limit == null || !Number.isFinite(limit) || limit < 0) return 1;
  const budget = Math.floor(limit);
  return budget === 0 ? 0 : Math.max(1, Math.ceil(count / budget));
}
