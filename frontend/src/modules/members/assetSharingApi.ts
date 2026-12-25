import { apiFetch } from "@/api/client";

export type RecipientKind =
  "user" | "group" | "role" | "guest" | "service_account";
export type RecipientRole = "viewer" | "editor";
export interface Recipient {
  principal_kind: RecipientKind;
  principal_id: string;
  label: string;
  role?: RecipientRole;
}
/** Who opens the item, and which of them change it. */
export type GeneralAccess = "restricted" | "project_view" | "project_edit";
export const recipientKey = (recipient: Recipient) =>
  `${recipient.principal_kind}:${recipient.principal_id}`;
export interface AssetSharing {
  general_access: GeneralAccess;
  restricted: boolean;
  edit_restricted: boolean;
  revision: string;
  recipients: Recipient[];
  latest_job_id: string | null;
}
export const sharingPath = (projectId: string, kind: string, assetId: string) =>
  `/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(kind)}/${encodeURIComponent(assetId)}/sharing`;

/** The recipients the chosen access keeps: everyone named when restricted,
 *  only editors when the project already views it, none when it edits it. */
export const namedRecipients = (value: AssetSharing): Recipient[] => {
  if (value.general_access === "restricted") return value.recipients;
  if (value.general_access === "project_view")
    return value.recipients.filter((recipient) => recipient.role === "editor");
  return [];
};

export const readSharing = (base: string) => apiFetch<AssetSharing>(base);
export const saveSharing = (base: string, value: AssetSharing) =>
  apiFetch<AssetSharing>(base, {
    method: "PUT",
    body: JSON.stringify({
      expected_revision: value.revision,
      general_access: value.general_access,
      recipients: namedRecipients(value).map(
        ({ principal_kind, principal_id, role }) => ({
          principal_kind,
          principal_id,
          role: role ?? "viewer",
        }),
      ),
    }),
  });
export const searchRecipients = (
  base: string,
  kind: RecipientKind | null,
  query: string,
  offset: number,
) => {
  const params = new URLSearchParams({
    search: query.trim(),
    limit: "50",
    offset: String(offset),
  });
  if (kind) params.set("principal_kind", kind);
  return apiFetch<{ options: Recipient[]; total: number; has_more?: boolean }>(
    `${base}/options?${params}`,
  );
};
