import { ApiRequestError } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import type { RelationshipTypeDetail } from "@/modules/ontology-studio/schemaApi";

/** Which side of the link kind this record takes. */
export type LinkRole = "from" | "to";

/** One way this record can be linked: a link kind and the side it takes. */
export interface LinkKindChoice {
  key: string;
  linkType: RelationshipTypeDetail;
  role: LinkRole;
  /** Project of the other side's records. */
  otherProjectId: string;
  /** Kind of the other side, or "*" for any kind. */
  otherEntityType: string;
}

export interface KindParent {
  name: string;
  parent_type: string | null;
}

/** The kind and every broader kind above it. */
export function kindAndAncestors(kind: string, kinds: KindParent[]): Set<string> {
  const parentOf = new Map(kinds.map((row) => [row.name, row.parent_type]));
  const seen = new Set<string>();
  let current: string | null | undefined = kind;
  while (current && !seen.has(current)) {
    seen.add(current);
    current = parentOf.get(current);
  }
  return seen;
}

/** The kind and every narrower kind under it, which is what a side accepts. */
export function kindAndDescendants(kind: string, kinds: KindParent[]): string[] {
  const found = new Set([kind]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const row of kinds) {
      if (row.parent_type && found.has(row.parent_type) && !found.has(row.name)) {
        found.add(row.name);
        grew = true;
      }
    }
  }
  return [...found].sort();
}

/**
 * The link kinds a record of ``recordType`` can take part in, as the server
 * checks them: the record's side names this project, and its kind is that
 * side's kind, a broader kind, or any kind. A link kind whose two sides both
 * fit offers both directions.
 */
export function linkKindChoices(
  linkTypes: RelationshipTypeDetail[],
  recordType: string,
  homeKinds: KindParent[],
  homeProjectId: string,
): LinkKindChoice[] {
  const fits = kindAndAncestors(recordType, homeKinds);
  const choices: LinkKindChoice[] = [];
  for (const linkType of linkTypes) {
    if (linkType.deprecated_at !== null) continue;
    const sides: Array<[LinkRole, string, string | null | undefined, string, string | null | undefined]> = [
      ["from", linkType.from_entity_type, linkType.from_type_project_id, linkType.to_entity_type, linkType.to_type_project_id],
      ["to", linkType.to_entity_type, linkType.to_type_project_id, linkType.from_entity_type, linkType.from_type_project_id],
    ];
    for (const [role, ownType, ownProject, otherType, otherProject] of sides) {
      if (ownProject) continue;
      if (ownType !== "*" && !fits.has(ownType)) continue;
      choices.push({
        key: `${linkType.name}:${role}`,
        linkType,
        role,
        otherProjectId: otherProject ?? homeProjectId,
        otherEntityType: otherType,
      });
    }
  }
  return choices;
}

/** The POST /ontology/relationships body for linking this record to another. */
export function linkRecordBody(
  projectId: string,
  choice: LinkKindChoice,
  recordId: string,
  otherRecordId: string,
) {
  return {
    project_id: projectId,
    relationship_type: choice.linkType.name,
    from_entity_id: choice.role === "from" ? recordId : otherRecordId,
    to_entity_id: choice.role === "from" ? otherRecordId : recordId,
  };
}

const LINK_SEARCH_PAGE_SIZE = 25;

/** The search URL for records of ``kinds`` in ``projectId``. No kinds is any kind. */
export function linkSearchPath(
  projectId: string,
  query: string,
  kinds: string[],
  offset: number,
): string {
  const params = new URLSearchParams({
    project_id: projectId,
    q: query,
    limit: String(LINK_SEARCH_PAGE_SIZE),
    offset: String(offset),
    include_all: "true",
  });
  for (const kind of kinds) params.append("entity_type", kind);
  return `/network/search?${params}`;
}

/** A link a person added by hand, which the record page may remove. */
export function isManualLink(row: {
  review_status?: string;
  lineage?: { projector_id: string | null } | null;
}): boolean {
  return (
    row.review_status === "manual_asserted" ||
    row.lineage?.projector_id === "manual_graph_fact_assertion"
  );
}

function serverDetail(error: ApiRequestError): string {
  return error.detail || error.message;
}

/** Plain copy for a failed link create or remove. */
export function linkErrorMessage(error: unknown): string {
  if (!(error instanceof ApiRequestError)) {
    return extractErrorMessage(
      error,
      defineSourceText("The link could not be saved."),
    );
  }
  switch (error.status) {
    case 403:
      return defineSourceText(
        "You do not have permission to change links in this project.",
      );
    case 404:
      return defineSourceText(
        "That record or link no longer exists, or you cannot read it.",
      );
    case 409:
      return defineSourceText("The link could not be changed: {detail}", {
        detail: serverDetail(error),
      });
    case 422:
      return defineSourceText("The link was refused: {detail}", {
        detail: serverDetail(error),
      });
    default:
      return serverDetail(error);
  }
}
