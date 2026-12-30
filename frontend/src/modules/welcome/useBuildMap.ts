import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  listRelationshipTypes,
  type RelationshipTypeRead,
} from "@/modules/pipelines/connectorAdminApi";
import { fetchProjectConnectors } from "@/modules/transforms/api";
import { fetchProjectWorkspace, type AssetDescriptor } from "@/modules/workspace/api";
import {
  entityFacetSchemaPath,
  type EntityTypeFacet,
} from "@/modules/workspace/useWorkspaceEntityFacets";

const POLL_MS = 3_000;

export interface BuildMap {
  data: AssetDescriptor[];
  objects: EntityType[];
  links: RelationshipTypeRead[];
  /** Records per object name. */
  counts: Record<string, number>;
  /** The type of each connected system, by connector id. */
  systems: Record<string, string>;
}

const EMPTY: BuildMap = { data: [], objects: [], links: [], counts: {}, systems: {} };

const byAge = (a: { created_at: string }, b: { created_at: string }) =>
  a.created_at.localeCompare(b.created_at);

/** What the project holds right now: data, objects, links and record counts,
 * read again every few seconds so each one shows up as the AI makes it. A part
 * that cannot be read keeps its last answer. Empty on every other step, so going
 * back never leaves the cards behind the AIs to pick from. */
export function useBuildMap(projectId: string, live: boolean): BuildMap {
  const [map, setMap] = useState<BuildMap>(EMPTY);
  useEffect(() => {
    if (!live) return;
    const controller = new AbortController();
    const { signal } = controller;
    let reading = false;
    const read = async () => {
      if (reading || document.hidden) return;
      reading = true;
      const [data, objects, links, facets, connectors] = await Promise.allSettled([
        fetchProjectWorkspace(projectId, {
          kind: ["connector", "document", "file", "datatable", "spreadsheet_workspace", "video"],
          sort: "created_at",
          direction: "desc",
          limit: 20,
          include_facets: false,
          include_tag_facets: false,
          include_total: false,
          signal,
        }),
        apiFetch<EntityType[]>(
          `/admin/entity-types?project_id=${projectId}&include_deprecated=false`,
          { signal },
        ),
        listRelationshipTypes({ projectId, includeDeprecated: false }),
        apiFetch<{ entity_types: EntityTypeFacet[] }>(
          entityFacetSchemaPath(projectId, { includeAll: true, includeProperties: false }),
          { signal },
        ),
        fetchProjectConnectors(projectId, signal),
      ]);
      reading = false;
      if (signal.aborted) return;
      setMap((last) => ({
        data: data.status === "fulfilled" ? data.value.assets : last.data,
        objects:
          objects.status === "fulfilled" ? [...objects.value].sort(byAge) : last.objects,
        links: links.status === "fulfilled" ? [...links.value].sort(byAge) : last.links,
        counts:
          facets.status === "fulfilled"
            ? Object.fromEntries(
                facets.value.entity_types.map((type) => [type.name, type.count ?? 0]),
              )
            : last.counts,
        systems:
          connectors.status === "fulfilled"
            ? Object.fromEntries(connectors.value.map((item) => [item.id, item.connector_type]))
            : last.systems,
      }));
    };
    const check = () => void read();
    check();
    const timer = window.setInterval(check, POLL_MS);
    document.addEventListener("visibilitychange", check);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [projectId, live]);
  return live ? map : EMPTY;
}
