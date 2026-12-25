/**
 * Client for the geographic clip surface.
 *
 * ``POST /network/geo/spatial-clip`` is the write half of the drawn region: it
 * asks which ROWS of a DataTable's GEOMETRY column fall inside the ring and
 * lands them as a new DataTable. The read half (``region-select``) answers
 * about entity positions and lives in ``regionSelectApi``; they are two
 * different execution paths on the server for the same reason they are two
 * calls here.
 *
 * The clip targets are discovered from the project's own table list rather
 * than a dedicated endpoint. A DataTable may declare at most one GEOMETRY
 * column, so "can this table be clipped" is a property of the column list the
 * list route already returns.
 */

import { ApiRequestError, apiFetch } from "@/api/client";
import type { LngLat } from "../drawing/types";
import { defineSourceText } from "@/lib/i18n";

/** The column type a clippable DataTable declares. Mirrors the server's. */
export const GEOMETRY_COLUMN_TYPE = "GEOMETRY";

/** DataTable display names are stored to 512 characters. */
export const MAX_CLIP_TABLE_NAME = 512;

interface DataTableColumn {
  name?: string | null;
  type?: string | null;
}

interface DataTableListRow {
  id: string;
  display_name: string;
  row_count?: number | null;
  columns?: DataTableColumn[] | null;
}

export interface ClipTarget {
  id: string;
  displayName: string;
  rowCount: number | null;
  /** The single GEOMETRY column the clip will test. */
  geometryColumn: string;
}

/**
 * The project's DataTables that can be clipped, in list order.
 *
 * A table carrying two GEOMETRY columns is dropped rather than guessed at:
 * the server refuses it with a 422, and offering it as a target would put that
 * refusal behind a click.
 */
export function geometryTargets(rows: DataTableListRow[]): ClipTarget[] {
  const targets: ClipTarget[] = [];
  for (const row of rows) {
    const geometryColumns = (row.columns ?? [])
      .filter(
        (column) =>
          (column?.type ?? "").toUpperCase() === GEOMETRY_COLUMN_TYPE &&
          Boolean(column?.name),
      )
      .map((column) => String(column.name));
    if (geometryColumns.length !== 1) continue;
    targets.push({
      id: row.id,
      displayName: row.display_name,
      rowCount: row.row_count ?? null,
      geometryColumn: geometryColumns[0],
    });
  }
  return targets;
}

export function fetchClipTargets(
  projectId: string,
  signal?: AbortSignal,
): Promise<ClipTarget[]> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<DataTableListRow[]>(`/tables?${params}`, { signal }).then(
    geometryTargets,
  );
}

export interface SpatialClipRequest {
  projectId: string;
  datatableId: string;
  polygon: { type: "Polygon"; coordinates: LngLat[][] };
  targetTableName: string;
  signal?: AbortSignal;
}

export interface SpatialClipResult {
  table_id: string;
  row_count: number;
  /** True when the geometry test ran inside DuckDB. */
  spatial_pushdown: boolean;
  bbox_pushdown: boolean;
  /** False on a host that cannot load duckdb-spatial. The rows are still exact. */
  spatial_extension_available: boolean;
  polygon_repaired: boolean;
  truncated: boolean;
}

/**
 * One sentence an analyst can act on, per way the clip can be refused.
 *
 * The three that need their own wording:
 *
 *  - **413** is a cap, and the server materializes nothing before raising it,
 *    so the recovery is a smaller region and the message has to say that no
 *    table was left behind.
 *  - **404** is what a role or branch denial looks like on this route (see
 *    ``verify_project_role``, which 404s rather than leaking existence), so it
 *    cannot be reported as "table deleted".
 *  - **503** is the geometry stack missing on the server, not a bad request.
 */
export function clipErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 413) {
      return (
        (error.detail ?? defineSourceText("The region matched more rows than one clip may return.")) +
        defineSourceText(". Nothing was created.")
      );
    }
    if (error.status === 404) {
      return defineSourceText("That table is no longer available to clip in this project.");
    }
    if (error.status === 503) {
      return defineSourceText("Geographic clipping is unavailable on this server.");
    }
    return error.detail ?? error.message;
  }
  return error instanceof Error ? error.message : defineSourceText("Clip failed.");
}

export function runSpatialClip(
  request: SpatialClipRequest,
): Promise<SpatialClipResult> {
  const { projectId, datatableId, polygon, targetTableName, signal } = request;
  return apiFetch<SpatialClipResult>("/network/geo/spatial-clip", {
    method: "POST",
    body: JSON.stringify({
      project_id: projectId,
      datatable_id: datatableId,
      polygon,
      target_table_name: targetTableName,
    }),
    signal,
  });
}
