/**
 * Which entity types declare an icon.
 *
 * ``EntityTypeDefinition.icon`` is an operator declaration -- a Tabler name
 * typed into a type definition -- and it is the only input to the map's icon
 * marks. It is DECLARED rather than inferred from the type's name, which is why
 * there is no fallback guess here: a type called "refinery" with no icon draws
 * a disc, because the pane knowing what a refinery looks like is not the same
 * as the ontology saying so.
 *
 * LOSING THIS MUST NOT COST THE MAP. The types route is the ontology's, and a
 * viewer who cannot read it -- or a request that simply fails -- gets an empty
 * map and therefore plain discs, which is exactly what a project with no
 * declared icons gets. An enhancement that can take the map down with it is not
 * an enhancement, and this one is fetched on every pane open.
 */

import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import { isEntityTypeColor } from "../nodeColorSource";

/** Stable identity for "no icons", so a pane that has none does not hand its
 *  consumers a new Map on every render and rebuild everything downstream. */
const NO_ICONS: ReadonlyMap<string, string> = new Map();
const NO_COLORS: ReadonlyMap<string, string> = new Map();

/** The two fields this module reads. The route answers a great deal more; a
 *  structural type says what a change to the rest cannot break. */
interface EntityTypeIconRow {
  name?: unknown;
  icon?: unknown;
  color?: unknown;
  geo_binding?: { render_as?: unknown } | null;
}

/** Types whose ontology says their entities read as density, not individuals.
 *
 *  A SET of the clustered types rather than a map of every type's mode: absent
 *  means ``point``, which is every binding that predates ``render_as``, so a
 *  map would be almost entirely default entries restating the default. */
export type GeoClusteredTypes = ReadonlySet<string>;

/** What one type's entities are worth at a glance. Mirrors the ontology's
 *  ``geo_binding.render_as``. */
export type GeoTypeRenderMode = "point" | "cluster";

const NO_CLUSTERED: GeoClusteredTypes = new Set<string>();

export interface GeoTypePresentation {
  icons: ReadonlyMap<string, string>;
  colors: ReadonlyMap<string, string>;
  clusteredTypes: GeoClusteredTypes;
}

export const EMPTY_TYPE_PRESENTATION: GeoTypePresentation = {
  icons: NO_ICONS,
  colors: NO_COLORS,
  clusteredTypes: NO_CLUSTERED,
};

export function entityTypeColorsFromRows(body: unknown): ReadonlyMap<string, string> {
  const colors = new Map<string, string>();
  for (const row of Array.isArray(body) ? (body as EntityTypeIconRow[]) : []) {
    if (typeof row?.name !== "string" || !row.name || typeof row.color !== "string") continue;
    const color = row.color.trim();
    if (isEntityTypeColor(color)) colors.set(row.name, color);
  }
  return colors;
}

/** Tabler renamed or omitted a small number of intuitive legacy names. Keep
 * persisted ontology declarations readable without weakening validation for
 * genuinely unknown icons. */
const LEGACY_TABLER_ICON_NAMES: Readonly<Record<string, string>> = {
  boxes: "packages",
  "check-square": "square-check",
  play: "player-play",
  store: "building-store",
  warehouse: "building-warehouse",
};

export function normalizeGeoEntityIconName(iconName: string): string {
  const normalized = iconName.trim();
  return LEGACY_TABLER_ICON_NAMES[normalized] ?? normalized;
}

export interface UseGeoEntityIconsArgs {
  projectId: string;
  /** Off until the pane has an artifact to draw. A pane drawing nothing has no
   *  use for the ontology's icons and should not spend a request on them. */
  enabled: boolean;
  /** Distinguishes branch checkouts of the same project. */
  scopeKey?: string;
  /** Re-read declarations after a live ontology invalidation. A feed may
   *  introduce a tracked type after the pane mounted, and its first visible
   *  fix must use the declared symbol rather than a permanent fallback disc. */
  refreshToken?: number;
}

/** The types whose binding says ``cluster``, from the raw rows.
 *
 *  Separate from the icon walk below it, and deliberately not folded into it:
 *  a type declares how it renders whether or not anybody ever picked a symbol
 *  for it, so clustering must not depend on the icon guard. Anything that is
 *  not the exact string ``cluster`` -- absent, null, a typo the server would
 *  have rejected but an older one may still hold -- reads as ``point``, which
 *  is the default every existing binding relies on.
 */
export function clusteredTypesFromRows(body: unknown): GeoClusteredTypes {
  const clustered = new Set<string>();
  for (const row of Array.isArray(body) ? (body as EntityTypeIconRow[]) : []) {
    if (typeof row?.name !== "string" || !row.name) continue;
    if (row.geo_binding?.render_as === "cluster") clustered.add(row.name);
  }
  return clustered;
}

export function useGeoEntityIcons({
  projectId,
  enabled,
  scopeKey = "main",
  refreshToken = 0,
}: UseGeoEntityIconsArgs): GeoTypePresentation {
  const [rows, setRows] = useState<({ key: string } & GeoTypePresentation) | null>(
    null,
  );
  const key = `${projectId}|${enabled}|${scopeKey}`;

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ project_id: projectId });
    void apiFetch<EntityTypeIconRow[]>(`/admin/entity-types?${params}`, {
      signal: controller.signal,
    })
      .then((body) => {
        if (controller.signal.aborted) return;
        const icons = new Map<string, string>();
        const colors = entityTypeColorsFromRows(body);
        const clusteredTypes = clusteredTypesFromRows(body);
        for (const row of Array.isArray(body) ? body : []) {
          // Both halves or neither: an icon with no type name cannot be bound
          // to a mark, and a type with a blank icon is a type that declared
          // nothing rather than one that declared "".
          if (typeof row?.name !== "string" || !row.name) continue;
          if (typeof row?.icon !== "string" || !row.icon.trim()) continue;
          icons.set(row.name, normalizeGeoEntityIconName(row.icon));
        }
        setRows({ key, icons, colors, clusteredTypes });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        // Silent on purpose, and the only silence in this pane that is. Every
        // other absence here is a statement about the DATA -- no basemap, no
        // terrain, nothing placed -- and an operator can act on each. This one
        // is a viewer whose role does not reach the ontology routes, where the
        // honest presentation is the map they would have got anyway: discs.
        setRows({ key, icons: NO_ICONS, colors: NO_COLORS, clusteredTypes: NO_CLUSTERED });
      });
    return () => controller.abort();
  }, [enabled, key, projectId, refreshToken]);

  // Discarded at READ time when the question changed, the same rule the
  // basemap and 3D config follow: a previous project's icons must not decide
  // what this one draws.
  return useMemo(
    () =>
      rows?.key === key
        ? { icons: rows.icons, colors: rows.colors, clusteredTypes: rows.clusteredTypes }
        : EMPTY_TYPE_PRESENTATION,
    [key, rows],
  );
}
