import { apiFetch } from "@/api/client";
import type {
  AdminConnector,
  AdminDataTable,
  AdminProject,
  ConnectorTypeSpec,
} from "@/api/types";
import type { TabularOntologyMapping } from "@/modules/tabular-ontology/api";

export interface ConnectorGroup {
  /** Null when this group represents tables uploaded directly (no
   *  connector ancestry). Render as "Manual uploads" in the UI. */
  connector: AdminConnector | null;
  tables: AdminDataTable[];
}

export function listAdminConnectors() {
  return apiFetch<AdminConnector[]>("/admin/connectors");
}

export function getAdminConnector(connectorId: string) {
  return apiFetch<AdminConnector>(`/admin/connectors/${connectorId}`);
}

export function getConnectorTypeSpec(connectorType: string) {
  return apiFetch<ConnectorTypeSpec>(
    `/connectors/types/${encodeURIComponent(connectorType)}`,
  );
}

export function listAdminTables() {
  return apiFetch<AdminDataTable[]>("/admin/tables");
}

export function listAdminProjects() {
  return apiFetch<AdminProject[]>("/admin/projects");
}

/** All active mappings for a project, in one call. */
export function listProjectMappings(projectId: string) {
  return apiFetch<TabularOntologyMapping[]>(
    `/projects/${projectId}/ontology/tabular/mappings`,
  );
}

export interface EntityTypeDefinitionRead {
  id: string;
  tenant_id: string | null;
  project_id: string | null;
  name: string;
  display_name: string;
  description: string | null;
  properties: Record<string, unknown>[];
  icon: string | null;
  color: string | null;
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
  created_by: string | null;
}

export interface RelationshipTypeRead {
  id: string;
  tenant_id: string | null;
  project_id: string | null;
  name: string;
  display_name: string;
  description: string | null;
  from_entity_type: string;
  to_entity_type: string;
  cardinality: string;
  properties: Record<string, unknown>[];
  inference_enabled: boolean;
  inference_policy: Record<string, unknown>;
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
  created_by: string | null;
}

export interface RelationshipTypePayload {
  project_id: string;
  name: string;
  display_name: string;
  description?: string | null;
  from_entity_type: string;
  to_entity_type: string;
  cardinality: string;
  properties?: Record<string, unknown>[];
  inference_enabled?: boolean;
  inference_policy?: Record<string, unknown>;
}

export interface RelationshipTypeUpdatePayload {
  display_name?: string | null;
  description?: string | null;
  from_entity_type?: string | null;
  to_entity_type?: string | null;
  cardinality?: string | null;
  properties?: Record<string, unknown>[] | null;
  inference_enabled?: boolean | null;
  inference_policy?: Record<string, unknown> | null;
}

export function listRelationshipTypes(params: {
  projectId: string;
  includeDeprecated?: boolean;
}) {
  const query = new URLSearchParams();
  query.set("project_id", params.projectId);
  if (params.includeDeprecated !== undefined) {
    query.set(
      "include_deprecated",
      params.includeDeprecated ? "true" : "false",
    );
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiFetch<RelationshipTypeRead[]>(`/admin/relationship-types${suffix}`);
}

export function createRelationshipType(payload: RelationshipTypePayload) {
  return apiFetch<RelationshipTypeRead>("/admin/relationship-types", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateRelationshipType(
  typeId: string,
  projectId: string,
  payload: RelationshipTypeUpdatePayload,
) {
  const query = new URLSearchParams({ project_id: projectId });
  return apiFetch<RelationshipTypeRead>(
    `/admin/relationship-types/${typeId}?${query.toString()}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}
