import { apiFetch } from "@/api/client";

/** Mirrors backend/api/public_apps/source_routes.py:PublicationSourceRequestOut. */
export interface AppSourceRequest {
  id: string;
  status: "pending" | "approved" | "revoked";
  /** A hosted App Workspace publication, or an external lapp_ app. */
  app_kind: "hosted" | "external";
  /** The publication's id, or the external app registration's id. */
  app_id: string;
  /** Null for an external app. */
  app_workspace_id: string | null;
  app_name: string;
  home_project_id: string;
  /** Null when the caller cannot see the project the app was published from. */
  home_project_name: string | null;
  requested_by: string | null;
  requested_by_name: string | null;
  requested_at: string;
  approved_at: string | null;
  revoked_at: string | null;
}

const base = (projectId: string) =>
  `/projects/${encodeURIComponent(projectId)}/publication-source-requests`;

export async function listAppSourceRequests(
  projectId: string,
  signal?: AbortSignal,
): Promise<AppSourceRequest[]> {
  const result = await apiFetch<{ requests: AppSourceRequest[] }>(base(projectId), {
    signal,
  });
  return result.requests;
}

export function decideAppSourceRequest(
  projectId: string,
  requestId: string,
  decision: "approve" | "revoke",
): Promise<AppSourceRequest> {
  return apiFetch<AppSourceRequest>(
    `${base(projectId)}/${encodeURIComponent(requestId)}/${decision}`,
    { method: "POST" },
  );
}
