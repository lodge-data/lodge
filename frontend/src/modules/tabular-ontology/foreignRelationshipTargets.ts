import { useEffect, useMemo, useState } from "react";

import {
  useOrganizationProjects,
  type OrganizationProject,
} from "@/hooks/useOrganizationProjects";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import {
  listRelationshipTypesDetailed,
  type RelationshipTypeDetail,
} from "@/modules/ontology-studio/schemaApi";
import { listTabularOntologyMappings, type TabularOntologyMapping } from "./api";
import type { RelationshipMappingDraft } from "./mappingDraftRelationships";

/** A link kind's target side that accepts records of any kind. */
export const ANY_TARGET_KIND = "*";

/** Whether a link kind's target side takes records of ``kind``. */
export function linkKindTakes(
  type: Pick<RelationshipTypeDetail, "to_entity_type">,
  kind: string,
): boolean {
  return type.to_entity_type === ANY_TARGET_KIND || type.to_entity_type === kind;
}

/** Another project's mappings that a link kind of this project can target. */
export interface ForeignTargetGroup {
  projectId: string;
  projectName: string;
  mappings: TabularOntologyMapping[];
}

export interface RelationshipTargetContext {
  /** The project whose mapping is being edited. */
  projectId: string;
  /** Active link kinds whose source side is this project. */
  linkTypes: RelationshipTypeDetail[];
  foreign: ForeignTargetGroup[];
  /** Other projects the caller can read that some link kind declares as a target side. */
  projects: OrganizationProject[];
  /** Every other project of the organization the caller can read. */
  readableProjects: OrganizationProject[];
  loading: boolean;
  error: string | null;
}

function mappingEntityType(mapping: TabularOntologyMapping): string {
  return String(mapping.mapping_config.entity_type ?? "");
}

/** The link kind a relationship names, when this project defines it. */
export function declaredLinkType(
  relationshipType: string,
  linkTypes: RelationshipTypeDetail[],
): RelationshipTypeDetail | null {
  return linkTypes.find((type) => type.name === relationshipType) ?? null;
}

/**
 * Groups another project's active mappings under that project. A mapping is
 * offered only when some link kind declares its project, and its kind or any
 * kind, as the target side, because a run refuses any other cross-project target.
 */
export function foreignTargetGroups(
  linkTypes: RelationshipTypeDetail[],
  projects: OrganizationProject[],
  mappingsByProject: Map<string, TabularOntologyMapping[]>,
): ForeignTargetGroup[] {
  return projects.flatMap((project) => {
    const declared = linkTypes.filter(
      (type) => type.to_type_project_id === project.id,
    );
    const mappings = (mappingsByProject.get(project.id) ?? []).filter(
      (mapping) =>
        mapping.status === "active" &&
        declared.some((type) => linkKindTakes(type, mappingEntityType(mapping))),
    );
    return mappings.length
      ? [{ projectId: project.id, projectName: project.name, mappings }]
      : [];
  });
}

/**
 * The targets a relationship row can pick. A link kind that declares another
 * project for its target side offers only that project's mappings of the
 * declared kind. A kind of this project offers this project's mappings. An
 * unknown or blank kind offers both, so choosing a target can fill the kind.
 */
export function targetOptionsFor(
  relationshipType: string,
  context: RelationshipTargetContext,
  localCandidates: TabularOntologyMapping[],
): { local: TabularOntologyMapping[]; foreign: ForeignTargetGroup[] } {
  const declared = declaredLinkType(relationshipType, context.linkTypes);
  if (!declared) return { local: localCandidates, foreign: context.foreign };
  if (!declared.to_type_project_id)
    return { local: localCandidates, foreign: [] };
  return {
    local: [],
    foreign: context.foreign
      .filter((group) => group.projectId === declared.to_type_project_id)
      .map((group) => ({
        ...group,
        mappings: group.mappings.filter((mapping) =>
          linkKindTakes(declared, mappingEntityType(mapping)),
        ),
      }))
      .filter((group) => group.mappings.length > 0),
  };
}

/** The one link kind that targets this project's kind, when exactly one does. */
export function soleLinkTypeFor(
  projectId: string,
  mapping: TabularOntologyMapping,
  linkTypes: RelationshipTypeDetail[],
): string | null {
  const matches = linkTypes.filter(
    (type) =>
      type.to_type_project_id === projectId &&
      linkKindTakes(type, mappingEntityType(mapping)),
  );
  return matches.length === 1 ? matches[0].name : null;
}

/** Whether a cross-project row names a link kind that declares its target. */
export function foreignTargetMatchesLinkType(
  entry: RelationshipMappingDraft,
  linkTypes: RelationshipTypeDetail[],
  target: TabularOntologyMapping | null,
): boolean {
  if (!entry.target_project_id) return true;
  const declared = declaredLinkType(entry.relationship_type, linkTypes);
  return Boolean(
    declared &&
      declared.to_type_project_id === entry.target_project_id &&
      (!target || linkKindTakes(declared, mappingEntityType(target))) &&
      (!entry.target_entity_type ||
        linkKindTakes(declared, entry.target_entity_type)),
  );
}

/** The mapping a row targets, in this project or in another one. */
export function selectedTarget(
  entry: RelationshipMappingDraft,
  context: RelationshipTargetContext,
  localCandidates: TabularOntologyMapping[],
): TabularOntologyMapping | null {
  if (!entry.target_mapping_id) return null;
  const pool = entry.target_project_id
    ? (context.foreign.find((group) => group.projectId === entry.target_project_id)
        ?.mappings ?? [])
    : localCandidates;
  return pool.find((mapping) => mapping.id === entry.target_mapping_id) ?? null;
}

/**
 * Link kinds and other projects' mappings for the relationship step. Loaded
 * only while the editor is open. Each project is read on its own Main.
 */
export function useRelationshipTargetContext(
  projectId: string,
  enabled: boolean,
): RelationshipTargetContext {
  const organization = useOrganizationProjects(
    projectId,
    "ontology.data.read",
    enabled,
  );
  const [linkTypes, setLinkTypes] = useState<{
    projectId: string;
    rows: RelationshipTypeDetail[];
    error: string | null;
  } | null>(null);
  const [mappings, setMappings] = useState<{
    key: string;
    byProject: Map<string, TabularOntologyMapping[]>;
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    listRelationshipTypesDetailed(projectId, controller.signal)
      .then((rows) => {
        if (controller.signal.aborted) return;
        setLinkTypes({
          projectId,
          rows: rows.filter(
            (row) => row.deprecated_at === null && !row.from_type_project_id,
          ),
          error: null,
        });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setLinkTypes({
          projectId,
          rows: [],
          error: extractErrorMessage(cause, defineSourceText("Failed to load link kinds")),
        });
      });
    return () => controller.abort();
  }, [enabled, projectId]);

  const currentTypes =
    linkTypes?.projectId === projectId ? linkTypes.rows : null;
  const targetProjects = useMemo(() => {
    const declared = new Set(
      (currentTypes ?? []).map((type) => type.to_type_project_id),
    );
    return organization.projects.filter((project) => declared.has(project.id));
  }, [currentTypes, organization.projects]);
  const mappingsKey = targetProjects.map((project) => project.id).join(",");

  useEffect(() => {
    if (!enabled || currentTypes === null || organization.loading) return;
    const controller = new AbortController();
    const ids = mappingsKey ? mappingsKey.split(",") : [];
    Promise.all(
      ids.map((id) =>
        listTabularOntologyMappings(id, undefined, false, controller.signal),
      ),
    )
      .then((rows) => {
        if (controller.signal.aborted) return;
        setMappings({
          key: mappingsKey,
          byProject: new Map(ids.map((id, index) => [id, rows[index]])),
          error: null,
        });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setMappings({
          key: mappingsKey,
          byProject: new Map(),
          error: extractErrorMessage(cause, defineSourceText("Failed to load other projects' mappings")),
        });
      });
    return () => controller.abort();
  }, [currentTypes, enabled, mappingsKey, organization.loading]);

  return useMemo(() => {
    const loadedMappings = mappings?.key === mappingsKey ? mappings : null;
    return {
      projectId,
      linkTypes: currentTypes ?? [],
      projects: targetProjects,
      readableProjects: organization.projects,
      foreign: loadedMappings
        ? foreignTargetGroups(
            currentTypes ?? [],
            targetProjects,
            loadedMappings.byProject,
          )
        : [],
      loading:
        enabled &&
        (currentTypes === null || organization.loading || loadedMappings === null),
      error:
        (linkTypes?.projectId === projectId ? linkTypes.error : null) ??
        organization.error ??
        loadedMappings?.error ??
        null,
    };
  }, [
    currentTypes,
    enabled,
    linkTypes,
    mappings,
    mappingsKey,
    organization.error,
    organization.loading,
    organization.projects,
    projectId,
    targetProjects,
  ]);
}
