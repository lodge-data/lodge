import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { OperationTypeSummary } from "@/modules/admin/entityTypes/types";

/**
 * Ontology vocabulary loading shared by every guided picker in
 * OntologyConfigPickers: entity types, relationship types, typed property
 * definitions, all live per-project.
 */

interface DeclaredProperty {
  name: string;
  type: string;
  description?: string;
  enum_values?: string[];
}

export interface EntityTypeOption {
  name: string;
  display_name: string;
  stratum: string;
  operational: boolean;
  states: { name: string; display_name: string }[];
  properties: DeclaredProperty[];
  // Full operation contract (parameter/effect schema, states) so the picker can
  // render each operation's requirements and effects, not just its label.
  operations: OperationTypeSummary[];
}

interface RelationshipTypeOption {
  name: string;
  display_name: string;
}

export interface PropertyDefinitionOption {
  name: string;
  display_name: string | null;
  value_type: string;
  enum_values: string[];
}

export interface OntologyVocabulary {
  entityTypes: EntityTypeOption[];
  relationshipTypes: RelationshipTypeOption[];
  propertyDefinitions: PropertyDefinitionOption[];
}

// One in-flight/cached fetch per project: three vocab lists shared by every
// picker on the canvas.
const vocabularyCache = new Map<string, Promise<OntologyVocabulary>>();
export const EMPTY_PROPERTY_DEFINITIONS: PropertyDefinitionOption[] = [];

function loadVocabulary(projectId: string): Promise<OntologyVocabulary> {
  const cached = vocabularyCache.get(projectId);
  if (cached) return cached;
  const query = `project_id=${encodeURIComponent(projectId)}`;
  const promise = Promise.all([
    apiFetch<
      {
        name: string;
        display_name: string;
        properties?: {
          name: string;
          type?: string;
          description?: string;
          enum_values?: string[];
        }[];
        operational_config?: {
          enabled?: boolean;
          states?: { name: string; display_name?: string }[];
        };
        stratum?: string;
        operation_types?: {
          id: string;
          name: string;
          display_name?: string;
          description?: string | null;
          target_entity_type?: string;
          parameter_schema?: Record<string, unknown>;
          allowed_source_states?: string[];
          resulting_state?: string | null;
          approval_policy?: Record<string, unknown>;
          side_effect_kind?: string;
          execution_adapter?: string;
          adapter_config?: Record<string, unknown>;
          effect_schema?: {
            version?: number;
            effects?: Array<Record<string, unknown>>;
          };
          status?: string;
        }[];
      }[]
    >(`/admin/entity-types?${query}`)
      .then((types) =>
        (types ?? []).map((type) => ({
          name: type.name,
          display_name: type.display_name,
          stratum: type.stratum || "world",
          operational:
            type.stratum === "operational" &&
            (Boolean(type.operational_config?.enabled) ||
              (type.operational_config?.states ?? []).length > 0),
          states: (type.operational_config?.states ?? []).map((state) => ({
            name: state.name,
            display_name: state.display_name || state.name,
          })),
          properties: (type.properties ?? []).map((property) => ({
            name: property.name,
            type: property.type || "string",
            description: property.description,
            enum_values: property.enum_values,
          })),
          operations: (type.operation_types ?? [])
            .filter((operation) => (operation.status ?? "active") === "active")
            .map((operation): OperationTypeSummary => ({
              id: operation.id,
              name: operation.name,
              display_name: operation.display_name || operation.name,
              description: operation.description ?? null,
              target_entity_type: operation.target_entity_type,
              parameter_schema: operation.parameter_schema,
              status: operation.status ?? "active",
              allowed_source_states: operation.allowed_source_states ?? [],
              resulting_state: operation.resulting_state ?? null,
              approval_policy: operation.approval_policy,
              side_effect_kind: operation.side_effect_kind,
              execution_adapter: operation.execution_adapter || "noop",
              adapter_config: operation.adapter_config,
              effect_schema: operation.effect_schema,
            })),
        })),
      )
      .catch(() => []),
    apiFetch<{ name: string; display_name: string }[]>(
      `/admin/relationship-types?${query}`,
    ).catch(() => []),
    apiFetch<PropertyDefinitionOption[]>(
      `/admin/ontology/property-definitions?${query}`,
    ).catch(() => []),
  ]).then(([entityTypes, relationshipTypes, propertyDefinitions]) => ({
    entityTypes: entityTypes ?? [],
    relationshipTypes: relationshipTypes ?? [],
    propertyDefinitions: propertyDefinitions ?? [],
  }));
  vocabularyCache.set(projectId, promise);
  return promise;
}

export function useOntologyVocabulary(projectId: string | undefined) {
  const [vocabulary, setVocabulary] = useState<OntologyVocabulary | null>(null);
  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    void loadVocabulary(projectId).then((loaded) => {
      if (!cancelled) setVocabulary(loaded);
    });
    return () => {
      cancelled = true;
    };
  }, [projectId]);
  return vocabulary;
}
