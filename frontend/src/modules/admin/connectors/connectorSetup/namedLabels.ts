import type { ItemPath } from "./useLoginPaths";

/** Saved names first, then names the server looked up for picks saved
 *  without one, so a chosen item is always shown by name. */
export function namedLabels(
  labels: Record<string, string>,
  paths: Record<string, ItemPath>,
): Record<string, string> {
  const named = { ...labels };
  for (const [id, path] of Object.entries(paths)) {
    if (!named[id] && path.found && path.name) named[id] = path.name;
  }
  return named;
}
