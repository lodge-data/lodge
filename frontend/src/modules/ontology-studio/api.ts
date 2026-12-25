import { apiFetch } from "@/api/client";
import type { CurationCounts } from "@/modules/admin/ontologyCuration/tabs";
import type { OntologyLiveStatus } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type { EntityType } from "@/modules/admin/entityTypes/types";

export type { CurationCounts };
// The studio shares admin's canonical entity/relationship type shapes rather
// than re-declaring them, so a schema field added in one place surfaces in
// both.
export type { EntityType };
export {
  listRelationshipTypes,
  type RelationshipTypeRead,
} from "@/modules/pipelines/connectorAdminApi";
export {
  fetchOntologyLiveStatus,
  isExtractionBatchLive,
} from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
export type {
  OntologyLiveStatus,
  ExtractionBatchRead,
} from "@/modules/admin/ontologyCompleteness/extractionBatchApi";

// ---------------------------------------------------------------------------
// Workspace row

export interface OntologyWorkspaceRead {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  settings_json: Record<string, unknown>;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export function fetchOntologyWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<OntologyWorkspaceRead> {
  return apiFetch<OntologyWorkspaceRead>(
    `/ontology-workspaces/${workspaceId}`,
    {
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// Validation report

export interface OntologyValidationIssue {
  severity: "error" | "warning";
  code: string;
  kind: string;
  subject: string;
  detail: string;
}

export interface OntologyValidationReport {
  generated_at: string;
  counts: Record<string, number>;
  issues: OntologyValidationIssue[];
  ok: boolean;
}

export function fetchValidationReport(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<OntologyValidationReport> {
  return apiFetch<OntologyValidationReport>(
    `/ontology-workspaces/${workspaceId}/validation`,
    { signal },
  );
}

// ---------------------------------------------------------------------------
// Vocabulary (existing admin endpoints, scoped to the studio's project)

// include_operations populates operation_types / operational_config so the
// schema detail panel can show operational state machines; relationship types
// come straight from listRelationshipTypes (re-exported above).
export function fetchEntityTypes(
  projectId: string,
  signal?: AbortSignal,
): Promise<EntityType[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    include_deprecated: "true",
    include_operations: "true",
  });
  return apiFetch<EntityType[]>(`/admin/entity-types?${params}`, { signal });
}

// ---------------------------------------------------------------------------
// Curation queue counts

export function fetchCurationCounts(
  projectId: string,
  signal?: AbortSignal,
): Promise<CurationCounts> {
  return apiFetch<CurationCounts>(
    `/admin/ontology/curation-counts?project_id=${projectId}`,
    { signal },
  );
}

// ---------------------------------------------------------------------------
// Studio sections

/** Explore records and lifecycles, build the model, and operate its actions. */
export const STUDIO_MODES = ["explore", "build", "operate"] as const;

export type StudioMode = (typeof STUDIO_MODES)[number];

/**
 * Sections, grouped by the mode that owns them. This is the source of truth
 * for BOTH: STUDIO_SECTIONS is derived from it, so a section can never be
 * declared and then left out of every nav rail -- a registration failure that
 * would otherwise show up as a section nothing can reach, with no error.
 */
export const MODE_SECTIONS = {
  explore: ["runtime"],
  operate: ["actions", "automations"],
  build: [
    "overview",
    "schema",
    "extraction",
    "resolution",
    "curation",
    "validation",
    "library",
  ],
} as const;

export const STUDIO_SECTIONS = [
  ...MODE_SECTIONS.explore,
  ...MODE_SECTIONS.build,
  ...MODE_SECTIONS.operate,
] as const;

export type StudioSection = (typeof STUDIO_SECTIONS)[number];

/** New Studio visits start in Explore. Explicit section links win. */
export const DEFAULT_STUDIO_SECTION: StudioSection = "runtime";

/** Which mode a section belongs to, so a deep link opens the right chrome. */
export function modeForSection(section: StudioSection): StudioMode {
  if (section === "runtime") return "explore";
  return (MODE_SECTIONS.operate as readonly string[]).includes(section)
    ? "operate"
    : "build";
}

export function isStudioSection(value: unknown): value is StudioSection {
  return (
    typeof value === "string" &&
    (STUDIO_SECTIONS as readonly string[]).includes(value)
  );
}

// The single source of truth for every section's sub-tab ids. Section shells
// derive their tab unions from this table and validate inbound deep links
// against it, so a renamed or added tab is a compile error rather than silent
// drift across the launcher and section files.
export const SECTION_TABS = {
  overview: [],
  runtime: ["records", "operations"],
  schema: ["entity-types", "relationships", "properties"],
  actions: [],
  automations: [],
  validation: [],
  extraction: ["sources", "runs", "entities"],
  resolution: ["setup", "name-rules", "runs", "decisions"],
  curation: ["facts", "extracted", "unbound", "revisions"],
  library: ["snapshots", "import-export", "migrate"],
} as const satisfies Record<StudioSection, readonly string[]>;

export type SchemaSubTab = (typeof SECTION_TABS)["schema"][number];
export type ExtractionSubTab = (typeof SECTION_TABS)["extraction"][number];
export type ResolutionSubTab = (typeof SECTION_TABS)["resolution"][number];
export type CurationSubTab = (typeof SECTION_TABS)["curation"][number];
export type LibrarySubTab = (typeof SECTION_TABS)["library"][number];

export function isSectionTab<S extends StudioSection>(
  section: S,
  value: string | undefined,
): value is (typeof SECTION_TABS)[S][number] {
  return (SECTION_TABS[section] as readonly string[]).includes(value ?? "");
}

export interface StudioNavigatePayload {
  tab?: string;
  entityType?: string;
  relationshipType?: string;
  runId?: string;
  mappingId?: string;
  contractId?: string;
  ruleId?: string;
  /** Action (operation) type name, for the actions table. */
  actionType?: string;
  sourceAssetKind?: string;
  sourceAssetId?: string;
  sourceLabel?: string;
}

// Live data the shell already fetches for its header pills, threaded down so
// sections render off it instead of re-fetching the same endpoints on first
// paint.
export interface StudioSharedData {
  status: OntologyLiveStatus | null;
  validation: OntologyValidationReport | null;
  curationCounts: CurationCounts | null;
}

export interface StudioSectionProps {
  projectId: string;
  workspaceId: string;
  refreshToken: number;
  requestRefresh: () => void;
  navigatePayload: StudioNavigatePayload | null;
  onNavigate: (section: StudioSection, payload?: StudioNavigatePayload) => void;
  shared: StudioSharedData;
  /** Hands freshly fetched curation counts to the shell, whose nav badge
   * would otherwise keep the pre-decision total until the next refresh. */
  onCurationCounts: (counts: CurationCounts) => void;
}
