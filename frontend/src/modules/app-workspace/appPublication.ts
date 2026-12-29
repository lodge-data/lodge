import { apiFetch } from "@/api/client";
import { fetchAppWorkspace } from "./api";
import { compileAppSource } from "./appCompiler";
import type { PublishedAppTheme, ThemeMode } from "./appTheme";
import type { WritebackReview } from "./writeback-review/types";

/** The theme a publish sends: what the app renders with, plus sign-in logo and browser favicon. */
export type PublishTheme = PublishedAppTheme & { logo?: string; favicon?: string };

/** A source project of a publication and where its owners' decision stands. */
export interface PublicAppSource {
  project_id: string;
  /** Null when the caller can no longer read the project. */
  project_name: string | null;
  status: "pending" | "approved" | "revoked";
  approved_at: string | null;
  revoked_at: string | null;
  /** Whether the app reads the project right now. */
  reading: boolean;
}

/** A document the app releases to its viewers as evidence. */
export interface PublicAppEvidenceDocument {
  document_id: string;
  /** Null when the caller cannot read the document's content. */
  title: string | null;
  /** Whether the app's viewers read it now: the person who released it still
   *  reads it, and it is still in a project the app reads. */
  released: boolean;
}

/** An app's public link, as its managers see it. */
export interface PublicAppPublication {
  id: string;
  revision: number;
  published_at: string;
  published_by: string | null;
  /** Null for callers who cannot manage it, and when the link must be
   *  re-issued (revoke, then publish again). */
  token: string | null;
  /** Empty for callers who cannot manage the publication. */
  sources: PublicAppSource[];
  /** The approved sources the app reads right now that the caller reads too:
   *  what the App Workspace preview lets the app read as the caller. */
  viewer_source_project_ids: string[];
  /** The documents the app releases as evidence. Empty for callers who cannot
   *  manage the publication. */
  evidence_documents: PublicAppEvidenceDocument[];
  /** ``system`` when each viewer chooses light or dark; ``light`` or ``dark``
   *  when the app is pinned to that mode and the publisher's colors. */
  theme_mode: ThemeMode;
  /** What a viewer who has not switched sees first when ``theme_mode`` is
   *  ``system``: their device's setting, or light or dark. */
  default_appearance: ThemeMode;
  /** The brand logo on the sign-in page as an inline `data:` image, or null. */
  logo: string | null;
  /** The browser tab favicon as an inline `data:` image, or null for Lodge's default. */
  favicon?: string | null;
  /** Whether the app shows the "Built with Lodge" badge and its sign-in line. */
  badge_shown: boolean;
  /** Self-serve subdomain label under ``subdomain_base``, or null. */
  subdomain_slug?: string | null;
  /** Full ``https://<slug>.<base>`` URL when a subdomain is configured. */
  subdomain_url?: string | null;
  /** Base domain for self-serve app subdomains (e.g. ``lodge.ac``), or null. */
  subdomain_base?: string | null;
}

export interface PublicAppPublicationState {
  writeback_warnings?: string[];
  writeback_review?: WritebackReview | null;
  publication: PublicAppPublication | null;
  can_manage: boolean;
  /** Base domain for self-serve app subdomains (e.g. ``lodge.ac``), even before first publish. */
  subdomain_base?: string | null;
  /** Whether the caller may open organization Custom Domains settings. */
  can_manage_custom_domains?: boolean;
}

const publicationPath = (workspaceId: string) =>
  `/app-workspaces/${encodeURIComponent(workspaceId)}/publication`;

export function fetchPublicAppPublication(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<PublicAppPublicationState> {
  return apiFetch<PublicAppPublicationState>(publicationPath(workspaceId), {
    signal,
  });
}

/** Set the other projects the app reads (the complete list). New ones wait for their owners. */
export function updatePublicAppSources(
  workspaceId: string,
  sourceProjectIds: string[],
): Promise<PublicAppPublicationState> {
  return apiFetch<PublicAppPublicationState>(
    `${publicationPath(workspaceId)}/sources`,
    {
      method: "PUT",
      body: JSON.stringify({ source_project_ids: sourceProjectIds }),
    },
  );
}

/**
 * Set the documents the app releases to its viewers (the complete list). Its
 * viewers then read their pages and the quotes cited from them.
 */
export function updatePublicAppEvidenceDocuments(
  workspaceId: string,
  documentIds: string[],
): Promise<PublicAppPublicationState> {
  return apiFetch<PublicAppPublicationState>(
    `${publicationPath(workspaceId)}/evidence-documents`,
    {
      method: "PUT",
      body: JSON.stringify({ evidence_document_ids: documentIds }),
    },
  );
}

/** Show or hide the "Built with Lodge" badge. Applies without republishing. */
export function updatePublicAppBadge(
  workspaceId: string,
  shown: boolean,
): Promise<PublicAppPublicationState> {
  return apiFetch<PublicAppPublicationState>(
    `${publicationPath(workspaceId)}/badge`,
    {
      method: "PUT",
      body: JSON.stringify({ shown }),
    },
  );
}

/** Assign or clear the app's self-serve subdomain. Applies without republishing. */
export function updatePublicAppSubdomain(
  workspaceId: string,
  slug: string | null,
): Promise<PublicAppPublicationState> {
  return apiFetch<PublicAppPublicationState>(
    `${publicationPath(workspaceId)}/subdomain`,
    {
      method: "PUT",
      body: JSON.stringify({ slug }),
    },
  );
}

export function revokePublicApp(workspaceId: string): Promise<void> {
  return apiFetch<void>(publicationPath(workspaceId), { method: "DELETE" });
}

/**
 * Build the app's saved revision with the workspace compiler and publish the
 * output under the app's public link (republishing keeps the link).
 *
 * The saved source is read fresh, so the bundle and the revision it is filed
 * under always agree; the server refuses a revision that moved meanwhile.
 */
export async function buildAndPublishPublicApp(
  workspaceId: string,
  theme: PublishTheme,
  sourceProjectIds?: string[],
  subdomainSlug?: string,
): Promise<PublicAppPublicationState> {
  const workspace = await fetchAppWorkspace(workspaceId);
  const compiled = await compileAppSource(
    workspace.source_files,
    workspace.dependencies,
  );
  return apiFetch<PublicAppPublicationState>(publicationPath(workspaceId), {
    method: "POST",
    body: JSON.stringify({
      revision: workspace.revision,
      javascript: compiled.javascript,
      css: compiled.css,
      theme,
      ...(sourceProjectIds ? { source_project_ids: sourceProjectIds } : {}),
      ...(subdomainSlug ? { subdomain_slug: subdomainSlug } : {}),
    }),
  });
}

export function publicAppLink(token: string, origin = window.location.origin) {
  return `${origin}/a/${token}`;
}
