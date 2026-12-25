import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import type { TabularOntologyMapping } from "./api";
import {
  ANY_TARGET_KIND,
  declaredLinkType,
  linkKindTakes,
  type RelationshipTargetContext,
} from "./foreignRelationshipTargets";
import type { RelationshipMappingDraft } from "./mappingDraftRelationships";
import { NO_SOURCE_RECORDS } from "./sourceRecords";

/** A namespace a relationship may find records of one kind by. */
export interface IdentifierTargetNamespace {
  name: string;
  display_name: string;
}

/**
 * Namespaces declared unique for ``entityType`` in ``projectId``: the ones a
 * save accepts for an identifier target there. Read on that project's Main.
 */
export function listIdentifierTargetNamespaces(
  projectId: string,
  entityType: string,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ entity_type: entityType });
  return apiFetch<IdentifierTargetNamespace[]>(
    `/projects/${encodeURIComponent(projectId)}/ontology/tabular/identifier-target-namespaces?${params}`,
    { signal },
  );
}

/** The kind a link kind fixes for its target side; null when it accepts any kind. */
export function declaredTargetKind(
  declared: RelationshipTargetContext["linkTypes"][number] | null | undefined,
): string | null {
  const kind = declared?.to_entity_type;
  return kind && kind !== ANY_TARGET_KIND ? kind : null;
}

/** The fields a row takes when it switches to matching by identifier. */
export function identifierTargetPatch(
  entry: RelationshipMappingDraft,
  linkTypes: RelationshipTargetContext["linkTypes"],
): Partial<RelationshipMappingDraft> {
  const declared = declaredLinkType(entry.relationship_type, linkTypes);
  return {
    target_identifier_namespace: "",
    ...NO_SOURCE_RECORDS,
    target_mapping_id: null,
    target_datatable_id: null,
    target_identity_columns: [],
    target_project_id: declared?.to_type_project_id ?? null,
    target_entity_type: declaredTargetKind(declared),
    source_columns: entry.source_columns.slice(0, 1),
  };
}

/**
 * Ids of the projects a row can find records in; null is this project. A link
 * kind that declares its target side offers only that project. Otherwise this
 * project and every readable project some link kind declares, since a run
 * refuses any other project.
 */
export function identifierProjectOptions(
  relationshipType: string,
  context: RelationshipTargetContext,
): (string | null)[] {
  const declared = declaredLinkType(relationshipType, context.linkTypes);
  const others = context.projects.map((project) => project.id);
  if (!declared) return [null, ...others];
  if (!declared.to_type_project_id) return [null];
  return others.filter((id) => id === declared.to_type_project_id);
}

/**
 * Kinds a row can target in a project. A declared link kind fixes its target
 * kind. Otherwise the kinds link kinds declare for that project, plus, in this
 * project, the kinds its active mappings create.
 */
export function identifierKindOptions(
  relationshipType: string,
  projectId: string | null,
  context: RelationshipTargetContext,
  localCandidates: TabularOntologyMapping[],
): string[] {
  const fixed = declaredTargetKind(
    declaredLinkType(relationshipType, context.linkTypes),
  );
  if (fixed) return [fixed];
  const kinds = new Set(
    context.linkTypes
      .filter((type) => (type.to_type_project_id ?? null) === projectId)
      .map((type) => type.to_entity_type)
      .filter((kind) => kind !== ANY_TARGET_KIND),
  );
  if (projectId === null) {
    for (const mapping of localCandidates) {
      const kind = String(mapping.mapping_config.entity_type ?? "");
      if (kind) kinds.add(kind);
    }
  }
  return [...kinds].sort();
}

/** The one link kind that targets this kind in this project, when exactly one does. */
export function soleLinkTypeForKind(
  projectId: string | null,
  kind: string,
  linkTypes: RelationshipTargetContext["linkTypes"],
): string | null {
  const matches = linkTypes.filter(
    (type) =>
      (type.to_type_project_id ?? null) === projectId && linkKindTakes(type, kind),
  );
  return matches.length === 1 ? matches[0].name : null;
}

export interface IdentifierNamespaceOptions {
  namespaces: IdentifierTargetNamespace[];
  loading: boolean;
  error: string | null;
}

/** The namespaces offered for one project and kind, reloaded when either changes. */
export function useIdentifierTargetNamespaces(
  projectId: string,
  entityType: string | null | undefined,
): IdentifierNamespaceOptions {
  const key = entityType ? `${projectId}:${entityType}` : "";
  const [loaded, setLoaded] = useState<{
    key: string;
    namespaces: IdentifierTargetNamespace[];
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!entityType) return;
    const controller = new AbortController();
    listIdentifierTargetNamespaces(projectId, entityType, controller.signal)
      .then((namespaces) => {
        if (!controller.signal.aborted)
          setLoaded({ key, namespaces, error: null });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setLoaded({
          key,
          namespaces: [],
          error: extractErrorMessage(
            cause,
            defineSourceText("Failed to load identifier types"),
          ),
        });
      });
    return () => controller.abort();
  }, [entityType, key, projectId]);

  const current = loaded?.key === key ? loaded : null;
  return {
    namespaces: current?.namespaces ?? [],
    loading: Boolean(entityType) && current === null,
    error: current?.error ?? null,
  };
}
