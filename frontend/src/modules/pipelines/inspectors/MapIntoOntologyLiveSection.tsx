import { useCallback, useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { useI18n } from "@/lib/i18n";

import type { ManagedPipelineRunNodeRead } from "../api";
import { InspectorSectionLabel } from "./Inspector";

const READINGS_REFRESH_MS = 5000;
const ENTITY_PAGE = 100;

interface TableApplied {
  datatable_id: string;
  display_name: string;
  entity_type: string;
  rows_applied: number;
}

interface EntityRow {
  id: string;
  canonical_name: string;
}

interface SnapshotValue {
  property_name: string;
  value: unknown;
  observed_at: string | null;
}

interface EntityReadings {
  entity: EntityRow;
  values: SnapshotValue[];
}

function tablesApplied(
  runNode: ManagedPipelineRunNodeRead | null | undefined,
): TableApplied[] {
  const raw = (runNode?.counts as Record<string, unknown> | undefined)
    ?.tables_applied;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is TableApplied =>
      typeof item === "object" &&
      item !== null &&
      typeof (item as TableApplied).datatable_id === "string" &&
      typeof (item as TableApplied).entity_type === "string",
  );
}

async function readEntities(
  projectId: string,
  entityType: string,
  limit: number,
  signal: AbortSignal,
): Promise<EntityReadings[]> {
  const project = encodeURIComponent(projectId);
  const listed = await apiFetch<EntityRow[] | { items: EntityRow[] }>(
    `/ontology/entities?project_id=${project}&entity_type=${encodeURIComponent(entityType)}&limit=${limit}`,
    { signal },
  );
  const entities = Array.isArray(listed) ? listed : listed.items;
  if (entities.length === 0) return [];
  const batch = await apiFetch<{
    items: Array<{ entity_id: string; values: SnapshotValue[] }>;
  }>(`/ontology/entities/timeseries-snapshot/batch?project_id=${project}`, {
    method: "POST",
    body: JSON.stringify({
      entity_ids: entities.map((entity) => entity.id),
      as_of: new Date().toISOString(),
      include_snapshot: true,
      include_history: false,
    }),
    signal,
  });
  const valuesById = new Map(
    batch.items.map((item) => [item.entity_id, item.values ?? []]),
  );
  return entities.map((entity) => ({
    entity,
    values: [...(valuesById.get(entity.id) ?? [])].sort((left, right) =>
      left.property_name.localeCompare(right.property_name),
    ),
  }));
}

function valueText(
  value: unknown,
  formatNumber: (value: number) => string,
): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return formatNumber(value);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function EntityTypeReadings({
  projectId,
  entityType,
}: {
  projectId: string;
  entityType: string;
}) {
  const { t: i18nT, formatNumber, formatRelativeTime } = useI18n();
  const [limit, setLimit] = useState(ENTITY_PAGE);
  const fetcher = useCallback(
    (signal: AbortSignal) => readEntities(projectId, entityType, limit, signal),
    [projectId, entityType, limit],
  );
  const { data, error } = usePolledFetch(
    `${projectId}:${entityType}:${limit}`,
    fetcher,
    READINGS_REFRESH_MS,
  );
  if (!data) {
    return error ? (
      <p role="alert" className="text-xs text-destructive">
        {error}
      </p>
    ) : (
      <Skeleton className="h-10 w-full" />
    );
  }
  if (data.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("No {type} records yet.", { type: entityType })}
      </p>
    );
  }
  return (
    <div className="space-y-2">
      {data.map(({ entity, values }) => (
        <div
          key={entity.id}
          className="rounded border border-border/70 px-2 py-1.5"
        >
          <div className="text-xs font-medium">{entity.canonical_name}</div>
          {values.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              {i18nT("No readings yet.")}
            </p>
          ) : (
            <dl className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs">
              {values.map((reading) => (
                <div key={reading.property_name} className="flex gap-1">
                  <dt className="text-muted-foreground">
                    {reading.property_name}
                  </dt>
                  <dd className="font-mono tabular-nums">
                    {valueText(reading.value, formatNumber)}
                  </dd>
                  {reading.observed_at ? (
                    <dd className="text-muted-foreground">
                      {formatRelativeTime(reading.observed_at)}
                    </dd>
                  ) : null}
                </div>
              ))}
            </dl>
          )}
        </div>
      ))}
      {data.length >= limit ? (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setLimit((current) => current + ENTITY_PAGE)}
        >
          {i18nT("Show more")}
        </Button>
      ) : null}
    </div>
  );
}

/** What a Map into ontology step did in its last window, and the latest readings
 *  of the records it maps, refreshed while the inspector is open. */
export function MapIntoOntologyLiveSection({
  runNode,
  projectId,
}: {
  runNode: ManagedPipelineRunNodeRead | null | undefined;
  projectId: string | undefined;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const tables = tablesApplied(runNode);
  const entityTypes = [
    ...new Set(tables.map((table) => table.entity_type)),
  ].sort();
  return (
    <div className="space-y-3" data-testid="map-into-ontology-live">
      <div>
        <InspectorSectionLabel>{i18nT("Last window")}</InspectorSectionLabel>
        {tables.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            {i18nT("No window has been mapped on this run yet.")}
          </p>
        ) : (
          <ul className="space-y-1 text-xs">
            {tables.map((table) => (
              <li
                key={table.datatable_id}
                className="flex justify-between gap-2"
              >
                <span className="break-words">{table.display_name}</span>
                <span className="shrink-0 font-mono tabular-nums">
                  {i18nT("{rows} rows applied", {
                    rows: formatNumber(table.rows_applied ?? 0),
                  })}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {projectId
        ? entityTypes.map((entityType) => (
            <div key={entityType}>
              <InspectorSectionLabel>
                {i18nT("Latest {type} readings", { type: entityType })}
              </InspectorSectionLabel>
              <EntityTypeReadings
                projectId={projectId}
                entityType={entityType}
              />
            </div>
          ))
        : null}
    </div>
  );
}
