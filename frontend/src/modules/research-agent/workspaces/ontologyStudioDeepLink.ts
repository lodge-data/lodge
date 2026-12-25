import {
  DEFAULT_STUDIO_SECTION,
  isStudioSection,
  type StudioNavigatePayload,
  type StudioSection,
} from "@/modules/ontology-studio/api";

interface StudioLocation {
  pathname: string;
  search: string;
}

export interface OntologyStudioDeepLink {
  section: StudioSection;
  payload: StudioNavigatePayload | null;
}

// Read Studio routes and explicit launches of this workspace. Unrelated
// conversation parameters must not change another tab's active section.
export function initialOntologyStudioDeepLink(
  location: StudioLocation,
  workspaceId?: string | null,
): OntologyStudioDeepLink {
  const params = new URLSearchParams(location.search);
  const explicitWorkspace =
    Boolean(workspaceId) &&
    ((params.get("workspace_kind") === "ontology" &&
      params.get("workspace_id") === workspaceId) ||
      params.get("map_workspace_id") === workspaceId);
  const isStudioRoute =
    explicitWorkspace ||
    location.pathname.includes("/ontology-studio/") ||
    location.pathname.includes("/workspaces/ontology/");
  if (!isStudioRoute) return defaultDeepLink();

  const requestedSection = params.get("section");
  const section =
    requestedSection === "setup"
      ? "extraction"
      : requestedSection === "rules"
        ? "automations"
        : requestedSection === "map"
          ? params.get("action_type")
            ? "actions"
            : params.get("entity_type")
              ? "schema"
              : "overview"
          : requestedSection;
  if (!isStudioSection(section)) return defaultDeepLink();

  const payload: StudioNavigatePayload = {};
  const tab = params.get("tab");
  const entityType = params.get("entity_type");
  const relationshipType = params.get("relationship_type");
  const runId = params.get("run_id");
  const mappingId = params.get("mapping_id");
  const contractId = params.get("contract_id");
  const ruleId = params.get("rule_id");
  const actionType = params.get("action_type");
  if (tab) payload.tab = tab;
  else if (requestedSection === "setup") payload.tab = "sources";
  else if (requestedSection === "map" && section === "schema")
    payload.tab = "entity-types";
  if (entityType) payload.entityType = entityType;
  if (relationshipType) payload.relationshipType = relationshipType;
  if (runId) payload.runId = runId;
  if (mappingId) payload.mappingId = mappingId;
  if (contractId) payload.contractId = contractId;
  if (ruleId) payload.ruleId = ruleId;
  if (actionType) payload.actionType = actionType;
  const sourceAssetKind = params.get("source_asset_kind");
  const sourceAssetId = params.get("source_asset_id");
  const sourceLabel = params.get("source_label");
  if (sourceAssetKind) payload.sourceAssetKind = sourceAssetKind;
  if (sourceAssetId) payload.sourceAssetId = sourceAssetId;
  if (sourceLabel) payload.sourceLabel = sourceLabel;
  return {
    section,
    payload: Object.keys(payload).length ? payload : null,
  };
}

function defaultDeepLink(): OntologyStudioDeepLink {
  return { section: DEFAULT_STUDIO_SECTION, payload: { tab: "records" } };
}
