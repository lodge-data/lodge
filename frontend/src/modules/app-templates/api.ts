/**
 * App template catalog, publishing and install. Shapes mirror
 * docs/architecture/app-templates.md and the backend routes exactly.
 */

import { browserReadUrl } from "@/api/browserUrls";
import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";

export type AppTemplateVisibility = "organization" | "everyone";

/** Store categories, in the order the store lists them. Mirrors
 *  ``backend.models.app_templates.CATEGORIES``; the server refuses others. */
export const APP_TEMPLATE_CATEGORIES = [
  "sales",
  "operations",
  "projects",
  "service",
  "people",
  "finance",
  "inventory",
] as const;
export type AppTemplateCategory = (typeof APP_TEMPLATE_CATEGORIES)[number];

/** Everyone reaches every organization, so only a system administrator may
 *  choose it; the server refuses it for anyone else. */
export function visibilityAllowed(
  visibility: AppTemplateVisibility,
  isSystemAdmin: boolean,
): boolean {
  return visibility === "organization" || isSystemAdmin;
}

/** A record type of the template project the installer answers for. */
export interface TemplateEntitySocket {
  name: string;
  display_name: string;
  description: string | null;
  stratum: "operational" | "world";
  /** State names of an operational type; empty for other types. */
  states: string[];
  /** Declared property names. */
  properties: string[];
  /** Name of the target project's type suggested as the binding. */
  suggestion: string | null;
}

/** A link type of the template project the installer answers for. */
export interface TemplateRelationshipSocket {
  name: string;
  display_name: string;
  description: string | null;
  /** Template record type names at each end. */
  from_entity_type: string;
  to_entity_type: string;
  suggestion: string | null;
}

/** An image on a template's store listing. */
export interface TemplateScreenshot {
  id: string;
  content_type: string;
}

/** Names of what an install creates besides the app and the types. */
export interface TemplateContents {
  operation_types: string[];
  rules: string[];
  pipelines: string[];
  agent_tasks: string[];
  functions: string[];
  connectors: string[];
}

export interface AppTemplate {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  visibility: AppTemplateVisibility;
  /** ``null`` when the publisher filed it under no category. */
  category: AppTemplateCategory | null;
  organization_name: string | null;
  published_at: string;
  /** The latest published version, 1 for the first publish. */
  version: number;
  entity_types: TemplateEntitySocket[];
  relationship_types: TemplateRelationshipSocket[];
  contents: TemplateContents;
  /** In listing order. The first is the store card's cover. */
  screenshots: TemplateScreenshot[];
}

/** Most screenshots one template's listing holds; the server enforces it. */
export const MAX_TEMPLATE_SCREENSHOTS = 6;
/** Largest screenshot the server accepts. */
export const MAX_TEMPLATE_SCREENSHOT_BYTES = 4 * 1024 * 1024;
/** Image types the server accepts, read from the bytes. */
export const TEMPLATE_SCREENSHOT_TYPES = "image/png,image/jpeg,image/webp";

export type SocketBinding = { bind: string } | { add: true } | { skip: true };

export interface AppTemplateInstallRequest {
  entity_types: Record<string, SocketBinding>;
  relationship_types: Record<string, SocketBinding>;
}

export interface AppTemplateNeedsFit {
  kind: string;
  name: string;
  missing: string[];
  definition: Record<string, unknown>;
}

export interface AppTemplateInstallReport {
  install_id: string;
  app_workspace_id: string;
  created: Record<string, number>;
  needs_fit: AppTemplateNeedsFit[];
  fit_prompt: string;
}

/** The catalog card the publish routes return. */
export interface AppTemplatePublication {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  visibility: AppTemplateVisibility;
  category: AppTemplateCategory | null;
  published_at: string;
  version: number;
}

export interface AppTemplatePublishRequest {
  app_id?: string;
  additional?: string[];
  reviewed_snapshot?: string;
  name: string;
  description: string | null;
  visibility: AppTemplateVisibility;
  category: AppTemplateCategory | null;
}

export interface PackageReview {
  items: {
    id: string;
    kind: string;
    name: string;
    mentioned_in_code: boolean;
    reason: string | null;
  }[];
  additional: string[];
  problems: string[];
  digest: string;
  publication: AppTemplatePublication | null;
}

export function reviewAppTemplate(
  projectId: string,
  appId: string,
  additional: string[] | undefined,
  signal: AbortSignal,
) {
  return apiFetch<PackageReview>(
    `/projects/${encodeURIComponent(projectId)}/app-template/review`,
    {
      method: "POST",
      signal,
      body: JSON.stringify({ app_id: appId, additional }),
    },
  );
}

function appQuery(appId?: string) {
  return appId ? `?app_id=${encodeURIComponent(appId)}` : "";
}

/** Templates installable into ``projectId``, with sockets and suggestions. */
export async function listAppTemplates(
  projectId: string,
  signal?: AbortSignal,
): Promise<AppTemplate[]> {
  const params = new URLSearchParams({ project_id: projectId });
  const page = await apiFetch<{ templates: AppTemplate[] }>(
    `/app-templates?${params}`,
    { signal },
  );
  return page.templates;
}

/** The project's active template row. Rejects with a 404 when unpublished. */
export function getAppTemplatePublication(
  projectId: string,
  signal?: AbortSignal,
): Promise<AppTemplatePublication> {
  return apiFetch<AppTemplatePublication>(
    `/projects/${encodeURIComponent(projectId)}/app-template`,
    { signal },
  );
}

/** Publishes the project as a template. On a published project it publishes
 *  again: the card and a fresh snapshot of the installable definitions. */
export function publishAppTemplate(
  projectId: string,
  request: AppTemplatePublishRequest,
): Promise<AppTemplatePublication> {
  return apiFetch<AppTemplatePublication>(
    `/projects/${encodeURIComponent(projectId)}/app-template`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function unpublishAppTemplate(
  projectId: string,
  appId?: string,
): Promise<void> {
  await apiFetch<void>(
    `/projects/${encodeURIComponent(projectId)}/app-template${appQuery(appId)}`,
    { method: "DELETE" },
  );
}

export function installAppTemplate(
  projectId: string,
  templateId: string,
  request: AppTemplateInstallRequest,
  /** The Library folder being browsed. Without one, the installed items land
   *  in the installer's My files, like any other create. */
  folderId?: string,
): Promise<AppTemplateInstallReport> {
  return apiFetch<AppTemplateInstallReport>(
    `/projects/${encodeURIComponent(projectId)}/app-templates/${encodeURIComponent(templateId)}/install`,
    {
      method: "POST",
      body: JSON.stringify(request),
      headers: libraryFolderHeaders(folderId),
    },
  );
}

/** Image URL of a listing screenshot, read through a template installable
 *  into ``projectId``. */
export function installableScreenshotUrl(
  templateId: string,
  screenshotId: string,
  projectId: string,
): string {
  return browserReadUrl(
    `/app-templates/${encodeURIComponent(templateId)}/screenshots/${encodeURIComponent(screenshotId)}`,
    `?${new URLSearchParams({ project_id: projectId })}`,
  );
}

function screenshotsPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/app-template/screenshots`;
}

/** Image URL of one of the template project's own listing screenshots. */
export function projectScreenshotUrl(
  projectId: string,
  screenshotId: string,
  appId?: string,
): string {
  return browserReadUrl(
    `${screenshotsPath(projectId)}/${encodeURIComponent(screenshotId)}`,
    appQuery(appId),
  );
}

/** The template project's listing screenshots, in order. */
export async function listTemplateScreenshots(
  projectId: string,
  signal?: AbortSignal,
  appId?: string,
): Promise<TemplateScreenshot[]> {
  const page = await apiFetch<{ screenshots: TemplateScreenshot[] }>(
    screenshotsPath(projectId) + appQuery(appId),
    { signal },
  );
  return page.screenshots;
}

/** Adds ``image`` as the listing's last screenshot. */
export function addTemplateScreenshot(
  projectId: string,
  image: Blob,
  appId?: string,
): Promise<TemplateScreenshot> {
  return apiFetch<TemplateScreenshot>(
    screenshotsPath(projectId) + appQuery(appId),
    {
      method: "POST",
      body: image,
    },
  );
}

/** Puts the listing's screenshots in ``ids`` order, which names each once. */
export async function reorderTemplateScreenshots(
  projectId: string,
  ids: string[],
  appId?: string,
): Promise<TemplateScreenshot[]> {
  const page = await apiFetch<{ screenshots: TemplateScreenshot[] }>(
    screenshotsPath(projectId) + appQuery(appId),
    { method: "PUT", body: JSON.stringify({ ids }) },
  );
  return page.screenshots;
}

export async function removeTemplateScreenshot(
  projectId: string,
  screenshotId: string,
  appId?: string,
): Promise<void> {
  await apiFetch<void>(
    `${screenshotsPath(projectId)}/${encodeURIComponent(screenshotId)}${appQuery(appId)}`,
    { method: "DELETE" },
  );
}

// ---------------------------------------------------------------------------
// Installs and updates (docs/architecture/app-templates.md, "Updating an installed app")

/** A project's app installed from a template, and whether it has an update. */
export interface AppTemplateInstallSummary {
  id: string;
  app_workspace_id: string;
  app_name: string;
  template_id: string | null;
  template_name: string | null;
  /** ``unpublished``: archived or no longer visible to this project.
   *  ``deleted``: the template project is gone. */
  template_status: "available" | "unpublished" | "deleted";
  version: number | null;
  latest_version: number | null;
  update_available: boolean;
  installed_at: string;
  last_updated_at: string | null;
}

export interface UpdateRelationshipSocket extends TemplateRelationshipSocket {
  /** Your type at the from end when that end is already bound; ``null``
   *  when it was left empty. For a new end, the suggestion. */
  resolved_from: string | null;
  resolved_to: string | null;
}

export type UpdateChoice = "yours" | "template";

export interface TypeChangeItem {
  kind: "entity type" | "relationship type";
  socket: string;
  target: string | null;
  summary: string;
  /** ``apply``: the update makes it. ``review``: listed, not applied. */
  action: "apply" | "review";
}

export interface DefinitionChangeItem {
  kind: string;
  /** The template's id for the definition; conflict answers are keyed by it. */
  source_id: string;
  name: string;
  action: "install" | "update" | "conflict" | "needs_fit" | "review";
  summary: string;
  missing: string[];
  yours: Record<string, unknown> | null;
  template: Record<string, unknown> | null;
  installed_id: string | null;
}

export type FileConflictKind =
  | "both_changed"
  | "both_added"
  | "you_deleted"
  | "template_deleted";

export interface FileChangeItem {
  path: string;
  status: "added" | "updated" | "merged" | "removed" | "conflict";
  conflict: FileConflictKind | null;
  base: string | null;
  ours: string | null;
  theirs: string | null;
  /** What the update writes; ``null`` deletes. A conflict carries markers. */
  result: string | null;
}

export interface DependencyChangeItem {
  name: string;
  status: "added" | "updated" | "removed" | "conflict";
  base: string | null;
  ours: string | null;
  theirs: string | null;
  result: string | null;
}

export interface AppTemplateUpdatePreview {
  install_id: string;
  template_id: string;
  template_name: string;
  app_workspace_id: string;
  app_name: string;
  from_version: number;
  to_version: number;
  app_revision: number;
  new_sockets: {
    entity_types: TemplateEntitySocket[];
    relationship_types: UpdateRelationshipSocket[];
  };
  unanswered: string[];
  type_changes: TypeChangeItem[];
  definitions: DefinitionChangeItem[];
  files: FileChangeItem[];
  dependencies: DependencyChangeItem[];
  source_directories: string[];
  conflicts: number;
  digest: string;
}

export interface AppTemplateUpdateRequest {
  to_version?: number;
  entity_types: Record<string, SocketBinding>;
  relationship_types: Record<string, SocketBinding>;
}

export type FileAnswer = { content: string } | { delete: true };

export interface AppTemplateUpdateApply extends AppTemplateUpdateRequest {
  to_version: number;
  digest: string;
  files: Record<string, FileAnswer>;
  dependencies: Record<string, UpdateChoice>;
  definitions: Record<string, UpdateChoice>;
}

export interface AppTemplateUpdateResult {
  from_version: number;
  to_version: number;
  updated_at: string;
  app_revision: number;
  /** Path to what the update did to it. */
  files: Record<string, string>;
  type_changes: TypeChangeItem[];
  installed: { kind: string; name: string }[];
  updated: string[];
  kept: string[];
  needs_fit: DefinitionChangeItem[];
  review: DefinitionChangeItem[];
  /** When something needs fit or review: the agent's first message. */
  fit_prompt: string | null;
}

function installsPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/app-template-installs`;
}

/** Apps installed from templates in the project, each with its update state. */
export async function listAppTemplateInstalls(
  projectId: string,
  appWorkspaceId: string | null,
  signal?: AbortSignal,
): Promise<AppTemplateInstallSummary[]> {
  const query = appWorkspaceId
    ? `?${new URLSearchParams({ app_workspace_id: appWorkspaceId })}`
    : "";
  const page = await apiFetch<{ installs: AppTemplateInstallSummary[] }>(
    `${installsPath(projectId)}${query}`,
    { signal },
  );
  return page.installs;
}

/** Everything an update would change, and every conflict. Writes nothing. */
export function previewAppTemplateUpdate(
  projectId: string,
  installId: string,
  request: AppTemplateUpdateRequest,
  signal?: AbortSignal,
): Promise<AppTemplateUpdatePreview> {
  return apiFetch<AppTemplateUpdatePreview>(
    `${installsPath(projectId)}/${encodeURIComponent(installId)}/update/preview`,
    { method: "POST", signal, body: JSON.stringify(request) },
  );
}

/** Applies the previewed update; refused when anything changed since. */
export function applyAppTemplateUpdate(
  projectId: string,
  installId: string,
  request: AppTemplateUpdateApply,
): Promise<AppTemplateUpdateResult> {
  return apiFetch<AppTemplateUpdateResult>(
    `${installsPath(projectId)}/${encodeURIComponent(installId)}/update`,
    { method: "POST", body: JSON.stringify(request) },
  );
}
