/**
 * The credit a 3D tile set declares for itself.
 *
 * This module was written when the buildings came from a global hosted set, so
 * it carried a hard-coded floor: two credits that were owed no matter what the
 * tileset said, because the geometry and the service had known owners. That
 * floor is gone, and its absence is the point.
 *
 * THE 3D TILES PATH IS NOW FOR A CUSTOMER'S OWN SELF-HOSTED SET -- a CAD or BIM
 * export of their own plant, on their own infrastructure. Nobody outside the
 * deployment owns it, so there is no credit this client can know to require. A
 * hard-coded credit here would be a false claim about where the geometry came
 * from, which is worse than no credit: it is the map asserting a provenance
 * that is not true.
 *
 * The BASEMAP's credits -- OpenStreetMap for the data, OpenFreeMap for serving
 * it -- are a different matter entirely and are mandatory. They are handled in
 * ``geoMapAttribution`` and mounted on the map itself, not here.
 *
 * So what is left is a harvest. A set that DOES declare an owner in its
 * ``asset.copyright`` -- a licensed regional import, a survey a contractor
 * retains rights over -- gets that credit shown for as long as the layer is
 * drawn. A set that declares nothing yields nothing, and the pane shows no
 * credit line at all, which is the honest answer for geometry the deployment
 * owns outright.
 */

/** Longest credit kept from a tileset. The strings are drawn into a corner of
 *  the canvas, and one runaway value from a set nobody has looked at would push
 *  the pane's other readouts off it. */
const CREDIT_MAX_CHARS = 120;

/** How a 3D Tiles asset declares who owns it. Semicolons, because that is the
 *  separator the spec's own examples use and what the sets in the wild emit. */
const CREDIT_SEPARATOR = ";";

/** Credit text reduced to the words a reader sees, for comparison only.
 *
 *  The copyright marker is dropped in all three spellings it arrives in before
 *  anything else, because it is the difference between "(C) City of Madison"
 *  and "© City of Madison" -- the same credit from two tiles of one set, which
 *  would otherwise both be drawn. A stray "c" left in the key is enough to make
 *  them different strings. */
function creditKey(credit: string): string {
  return credit
    .replace(/©|\(c\)|\bcopyright\b/gi, " ")
    .replace(/[^a-z0-9]+/gi, " ")
    .trim()
    .toLowerCase();
}

/**
 * The credits a tileset's ``asset.copyright`` declares.
 *
 * Anything that is not a non-empty string yields nothing. A tileset is remote
 * data and this value is rendered into the pane, so it is bounded here rather
 * than trusted: unbounded, one malformed set turns the credit line into a
 * banner across the map.
 */
export function parseTilesetCopyright(raw: unknown): string[] {
  if (typeof raw !== "string") return [];
  const seen = new Set<string>();
  const credits: string[] = [];
  for (const part of raw.split(CREDIT_SEPARATOR)) {
    const trimmed = part.trim().slice(0, CREDIT_MAX_CHARS);
    if (!trimmed) continue;
    const key = creditKey(trimmed);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    credits.push(trimmed);
  }
  return credits;
}

/**
 * ``existing`` plus whatever ``raw`` declares that is not already in it.
 *
 * Returns the SAME array when nothing is new. That is what lets the caller
 * write ``setCredits((previous) => addTilesetCredits(previous, copyright))``
 * from a per-tile callback without re-rendering the pane: React bails out on an
 * identical reference, and this fires once per loaded tile across a whole site.
 */
export function addTilesetCredits(
  existing: readonly string[],
  raw: unknown,
): readonly string[] {
  const incoming = parseTilesetCopyright(raw);
  if (incoming.length === 0) return existing;
  const seen = new Set(existing.map(creditKey));
  const added = incoming.filter((credit) => !seen.has(creditKey(credit)));
  return added.length === 0 ? existing : [...existing, ...added];
}

/**
 * The line the pane draws, or null when there is nothing to say.
 *
 * Two ways to get null, and they are different facts: there is no layer, or the
 * set claims no owner. Both are correctly silent.
 *
 * ``drawn`` is the caller's own "is there a layer" answer rather than a second
 * derivation of it. That is what makes the credit impossible to lose while the
 * geometry is on screen: a declared owner is shown for exactly as long as their
 * geometry is being drawn, and there is no separate condition that can drift
 * away from it.
 */
export function tiles3dAttribution(
  drawn: boolean,
  credits: readonly string[] = [],
): string | null {
  if (!drawn) return null;
  const seen = new Set<string>();
  const shown: string[] = [];
  for (const credit of credits) {
    const key = creditKey(credit);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    shown.push(credit);
  }
  return shown.length > 0 ? shown.join(" · ") : null;
}
