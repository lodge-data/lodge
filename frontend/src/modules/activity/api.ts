import { apiFetch } from "@/api/client";

export interface ActivityEntry {
  id: string;
  verb: string;
  actor_id: string | null;
  /** Server-hydrated display name of the actor. ``null`` when the
   * event has no actor (system events) or when the user row no
   * longer exists. Falls back to a UUID prefix in the UI. */
  actor_display_name: string | null;
  project_id: string | null;
  asset_kind: string | null;
  asset_id: string | null;
  payload: Record<string, unknown>;
  emitted_at: string;
}

export interface ActivityPage {
  entries: ActivityEntry[];
  next_cursor: string | null;
}

function activityQuery(opts: { cursor?: string; limit?: number }): string {
  const params = new URLSearchParams();
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export async function listProjectActivity(
  projectId: string,
  opts: { cursor?: string; limit?: number } = {},
): Promise<ActivityPage> {
  return apiFetch<ActivityPage>(
    `/projects/${projectId}/activity${activityQuery(opts)}`,
  );
}

export async function listAssetActivity(
  kind: string,
  assetId: string,
  opts: { cursor?: string; limit?: number } = {},
): Promise<ActivityPage> {
  return apiFetch<ActivityPage>(
    `/assets/${kind}/${assetId}/activity${activityQuery(opts)}`,
  );
}
