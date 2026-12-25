/**
 * Which moving entities the map asks about.
 *
 * WHICH ENTITIES ARE ASKED FOR IS DECIDED BY THE ONTOLOGY, not by the pane. A
 * type carries ``geo_track_binding`` when an operator has declared which
 * time-series properties hold its latitude and longitude; a type without one
 * does not move, and asking for its track would spend a request to be told so.
 *
 * AND THEY ARE LISTED BY TYPE RATHER THAN TAKEN FROM THE SCENE, which is the
 * part that is easy to get wrong. A moving asset usually has NO placement row:
 * its position is its latest observation, not a static property, so there is
 * nothing for ``geo_binding`` to resolve and the packed graph -- which carries
 * only placed nodes -- never mentions it. Reading the ids off the scene finds a
 * fleet of exactly zero trucks and reports "no trajectories".
 */

import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";

/** One page of the entity list. The route answers at most 201 per call, so a
 *  type with more entities is read page by page until a short page. Every
 *  entity is listed: a capped list left the 201st person of a type with no
 *  history at all, drawn nowhere and reported by nothing. The track reads
 *  that follow are already chunked well under the tracks route's own cap. */
export const TRACK_ENTITY_PAGE_SIZE = 200;

/** The one field this module reads off a type. A structural type says what a
 *  change to the rest of that route cannot break. */
interface EntityTypeTrackRow {
  name?: unknown;
  geo_track_binding?: unknown;
}

const NO_TYPES: ReadonlySet<string> = new Set();

/** Types whose entities move, per the ontology's own declaration. */
function useMovingTypes(
  projectId: string,
  enabled: boolean,
  refreshToken: number,
): ReadonlySet<string> {
  const [rows, setRows] = useState<{ key: string; names: string[] } | null>(
    null,
  );
  const key = `${projectId}|${enabled}`;

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ project_id: projectId });
    void apiFetch<EntityTypeTrackRow[]>(`/admin/entity-types?${params}`, {
      signal: controller.signal,
    })
      .then((answer) => {
        if (controller.signal.aborted) return;
        const names: string[] = [];
        for (const row of Array.isArray(answer) ? answer : []) {
          const binding = row?.geo_track_binding;
          // ``{}`` is the default and means "does not move". Only a binding
          // naming its coordinate properties counts.
          if (!binding || typeof binding !== "object") continue;
          if (Object.keys(binding as object).length === 0) continue;
          if (typeof row?.name === "string" && row.name) names.push(row.name);
        }
        setRows({ key, names });
      })
      .catch(() => {
        // Deliberately silent: see the module note. The map keeps its marks.
        if (!controller.signal.aborted) setRows({ key, names: [] });
      });
    return () => controller.abort();
  }, [enabled, key, projectId, refreshToken]);

  return useMemo(
    () => (rows?.key === key ? new Set(rows.names) : NO_TYPES),
    [key, rows],
  );
}

/** Every id of one moving type, in the list route's order, page by page. A
 *  page that fails ends the listing with the pages already read: a partial
 *  fleet still draws, where discarding them would draw none of it. */
export async function listTrackEntityIds(
  projectId: string,
  entityType: string,
  signal: AbortSignal,
): Promise<string[]> {
  const ids: string[] = [];
  for (let offset = 0; !signal.aborted; offset += TRACK_ENTITY_PAGE_SIZE) {
    const params = new URLSearchParams({
      project_id: projectId,
      entity_type: entityType,
      limit: String(TRACK_ENTITY_PAGE_SIZE),
      offset: String(offset),
      // Moving assets are operational objects. The ontology list defaults
      // to world entities, so omitting this flag silently returns an empty
      // fleet even when the track binding and telemetry are healthy.
      include_all: "true",
      view: "summary",
    });
    let rows: { id?: unknown }[];
    try {
      const answer = await apiFetch<
        { id?: unknown }[] | { entities?: { id?: unknown }[] }
      >(`/ontology/entities?${params}`, { signal });
      rows = Array.isArray(answer)
        ? answer
        : Array.isArray(answer?.entities)
          ? answer.entities
          : [];
    } catch {
      break;
    }
    for (const row of rows) {
      if (typeof row?.id === "string") ids.push(row.id);
    }
    if (rows.length < TRACK_ENTITY_PAGE_SIZE) break;
  }
  return ids;
}

export interface GeoTrackEntities {
  /** Types whose entities move, per the ontology. */
  movingTypes: ReadonlySet<string>;
  /** Every entity of every moving type. */
  entityIds: string[];
  /** The same ids grouped by type, so each type gets an early read. */
  entityGroups: string[][];
}

export function useGeoTrackEntities(
  projectId: string,
  enabled: boolean,
  discoveryToken: number,
): GeoTrackEntities {
  const movingTypes = useMovingTypes(projectId, enabled, discoveryToken);
  const typesKey = [...movingTypes].sort().join(",");
  // A live invalidation can announce a new identity without changing the set
  // of moving types. Refresh discovery as well as the track payload or an
  // already-open map will update known vehicles forever while never learning
  // about a vehicle that joined after mount.
  const entitiesKey = `${projectId}|${typesKey}`;

  const [ids, setIds] = useState<{
    key: string;
    value: string[];
    groups: string[][];
  } | null>(null);
  useEffect(() => {
    if (!enabled || typesKey === "") return;
    const controller = new AbortController();
    const names = typesKey.split(",");
    void Promise.all(
      names.map((name) =>
        listTrackEntityIds(projectId, name, controller.signal),
      ),
    ).then((answers) => {
      if (controller.signal.aborted) return;
      const groups = answers.filter((group) => group.length > 0);
      setIds({ key: entitiesKey, value: groups.flat(), groups });
    });
    return () => controller.abort();
  }, [discoveryToken, enabled, entitiesKey, projectId, typesKey]);

  const entityIds = useMemo(
    () => (ids?.key === entitiesKey ? ids.value : []),
    [entitiesKey, ids],
  );
  const entityGroups = useMemo(
    () => (ids?.key === entitiesKey ? ids.groups : []),
    [entitiesKey, ids],
  );
  return useMemo(
    () => ({ movingTypes, entityIds, entityGroups }),
    [entityGroups, entityIds, movingTypes],
  );
}
