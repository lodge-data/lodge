import { apiFetch as request } from "@/api/client";

/** The guests of the tenant: outside people who read through published apps. */

export type GuestStatus = "invited" | "active" | "suspended";

export interface ProjectGuestLink {
  id: string;
  entity_id: string;
  entity_name: string | null;
  entity_type: string | null;
  status: "pending" | "verified";
}

export interface GuestRow {
  id: string;
  email: string | null;
  display_name: string;
  status: GuestStatus;
  created_via: "invite" | "identity_provider" | "sign_in_link";
  is_minor: boolean;
  last_sign_in_at: string | null;
  verified_links: number;
  consent_active: boolean;
  /** The guest chose a password and authenticator to sign in with. */
  password_set: boolean;
  /** Populated when listing guests filtered by ``project_id``. */
  project_links?: ProjectGuestLink[];
}

export interface GuestLink {
  id: string;
  project_id: string;
  entity_id: string;
  entity_name: string | null;
  entity_type: string | null;
  identifier: string;
  status: "pending" | "verified";
  verified_by: "mailbox" | "identity_provider" | "staff" | null;
  verified_at: string | null;
}

export interface GuestGuardianship {
  id: string;
  relationship: "parent" | "guardian" | "other";
  /** `guardian` when this guest is the guardian, `minor` when they are the minor. */
  role: "guardian" | "minor";
  other_guest_id: string;
  other_name: string;
}

export interface GuestConsent {
  id: string;
  statement: string;
  granted_at: string;
  granted_by_identity: string;
  revoked_by_identity: string | null;
  granted_by_guest_id: string | null;
  granted_by_user_id: string | null;
  evidence: string | null;
  revoked_at: string | null;
}

/** A hosted app the guest may sign in to; `available` says whether it opens now. */
export interface GuestAppGrant {
  id: string;
  name: string;
  project_id: string;
  available: boolean;
}

export interface GuestDetail extends Omit<GuestRow, "verified_links"> {
  apps: GuestAppGrant[];
  created_at: string;
  suspended_at: string | null;
  suspended_reason: string | null;
  links: GuestLink[];
  guardianships: GuestGuardianship[];
  consents: GuestConsent[];
}

export interface GuestApp {
  id: string;
  name: string;
  project_id: string;
}

export interface EntityMatch {
  id: string;
  canonical_name: string | null;
  entity_type: string;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  body: JSON.stringify(body),
});

export function guestsApiForTenant(tenantId: string) {
  const apiFetch: typeof request = (path, init = {}) => {
    const headers = new Headers(init.headers);
    headers.set("X-Tenant-Id", tenantId);
    return request(path, { ...init, headers });
  };
  return {
    list: (
      params: {
        q?: string;
        status?: string;
        project_id?: string;
        limit?: number;
        offset?: number;
      },
      signal?: AbortSignal,
    ) => {
      const query = new URLSearchParams();
      for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== "") query.set(key, String(value));
      }
      return apiFetch<{ total: number; items: GuestRow[] }>(
        `/admin/guests?${query}`,
        { signal },
      );
    },
    get: (id: string, signal?: AbortSignal) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}`, { signal }),
    apps: () => apiFetch<GuestApp[]>("/admin/guests/apps"),
    invite: (body: {
      email: string;
      display_name: string;
      is_minor: boolean;
      send_link_app_id?: string;
    }) => apiFetch<GuestDetail>("/admin/guests", json(body)),
    update: (id: string, body: { display_name?: string; is_minor?: boolean }) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    suspend: (id: string, reason: string | null) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/suspend`, json({ reason })),
    reinstate: (id: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/reinstate`, {
        method: "POST",
      }),
    signOut: (id: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/sign-out`, { method: "POST" }),
    /** Clear the guest's password and authenticator and end every session. */
    resetSignIn: (id: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/reset-sign-in`, { method: "POST" }),
    remove: (id: string) =>
      apiFetch<void>(`/admin/guests/${id}`, { method: "DELETE" }),
    /** Let the guest open an app, and optionally email them a sign-in link for it. */
    grantApp: (id: string, appWorkspaceId: string, sendLink: boolean) =>
      apiFetch<GuestDetail>(
        `/admin/guests/${id}/apps`,
        json({ app_workspace_id: appWorkspaceId, send_link: sendLink }),
      ),
    /** Take the app away; the guest's sessions on it end at once. */
    removeApp: (id: string, appWorkspaceId: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/apps/${appWorkspaceId}`, {
        method: "DELETE",
      }),
    sendLink: (id: string, appWorkspaceId: string) =>
      apiFetch<{ status: string }>(
        `/admin/guests/${id}/sign-in-link`,
        json({ app_workspace_id: appWorkspaceId }),
      ),
    link: (
      id: string,
      body: {
        project_id: string;
        entity_id: string;
        identifier?: string;
        attest: boolean;
      },
    ) => apiFetch<GuestDetail>(`/admin/guests/${id}/links`, json(body)),
    unlink: (id: string, linkId: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/links/${linkId}`, {
        method: "DELETE",
      }),
    addGuardian: (
      id: string,
      body: {
        guardian_guest_id: string;
        relationship: GuestGuardianship["relationship"];
      },
    ) => apiFetch<GuestDetail>(`/admin/guests/${id}/guardians`, json(body)),
    removeGuardian: (id: string, guardianshipId: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/guardians/${guardianshipId}`, {
        method: "DELETE",
      }),
    recordConsent: (id: string, evidence: string) =>
      apiFetch<GuestDetail>(`/admin/guests/${id}/consents`, json({ evidence })),
    revokeConsent: (id: string, consentId: string) =>
      apiFetch<GuestDetail>(
        `/admin/guests/${id}/consents/${consentId}/revoke`,
        {
          method: "POST",
        },
      ),
    projects: () => apiFetch<{ id: string; name: string }[]>("/projects"),
    searchRecords: (projectId: string, search: string) =>
      apiFetch<{ items: EntityMatch[] }>(
        `/ontology/entities/page?project_id=${encodeURIComponent(projectId)}&view=summary&limit=8&search=${encodeURIComponent(search)}`,
      ),
  };
}

export type GuestsApi = ReturnType<typeof guestsApiForTenant>;
