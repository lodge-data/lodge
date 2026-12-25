import { apiFetch } from "@/api/client";
import type { PublicAppSource } from "@/modules/app-workspace/appPublication";
import type { WritebackReview } from "@/modules/app-workspace/writeback-review/types";
import type {
  AccessRead,
  AccessUpdate,
} from "@/modules/app-workspace/publicAppAccess";

/** A frontend built on the Lodge SDKs, registered to read one project. */
export interface ExternalApp {
  id: string;
  name: string;
  /** The public app id the SDK sends. Not a secret. */
  app_id: string;
  /** Exact web origins; plain-http ones are localhost, for development only. */
  allowed_origins: string[];
  created_at: string;
  access: AccessRead;
  /** The other projects the app reads and where each approval stands. */
  sources: PublicAppSource[];
}

export interface ExternalAppList {
  writeback_warnings?: string[];
  writeback_review?: WritebackReview | null;
  apps: ExternalApp[];
  can_manage: boolean;
}

const base = (projectId: string) =>
  `/projects/${encodeURIComponent(projectId)}/external-apps`;

export function listExternalApps(
  projectId: string,
  signal?: AbortSignal,
): Promise<ExternalAppList> {
  return apiFetch<ExternalAppList>(base(projectId), { signal });
}

export function registerExternalApp(
  projectId: string,
  body: {
    name: string;
    allowed_origins: string[];
    access: AccessUpdate;
    source_project_ids?: string[];
  },
): Promise<ExternalApp> {
  return apiFetch<ExternalApp>(base(projectId), {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateExternalApp(
  projectId: string,
  appId: string,
  body: {
    name?: string;
    allowed_origins?: string[];
    source_project_ids?: string[];
  },
): Promise<ExternalApp> {
  return apiFetch<ExternalApp>(
    `${base(projectId)}/${encodeURIComponent(appId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  );
}

export function externalAppAccessPath(
  projectId: string,
  appId: string,
): string {
  return `${base(projectId)}/${encodeURIComponent(appId)}/access`;
}

/** The configuration test, using a registered app's stored secret when one is named. */
export function externalAppTestPath(projectId: string, appId?: string): string {
  const query = appId ? `?external_app_id=${encodeURIComponent(appId)}` : "";
  return `${base(projectId)}/access/test${query}`;
}

export function revokeExternalApp(
  projectId: string,
  appId: string,
): Promise<void> {
  return apiFetch<void>(`${base(projectId)}/${encodeURIComponent(appId)}`, {
    method: "DELETE",
  });
}
