/** The installer's project types, read for answering a template's sockets. */

import {
  listEntityTypes,
  listRelationshipTypesDetailed,
} from "@/modules/ontology-studio/schemaApi";

import type { TargetOntology } from "./bindingForm";
import { withReadableError } from "./useAppTemplateCatalog";

export function loadTargetOntology(
  projectId: string,
  signal: AbortSignal,
): Promise<TargetOntology> {
  return withReadableError(
    Promise.all([
      listEntityTypes(projectId, signal, { includeOperations: false }),
      listRelationshipTypesDetailed(projectId, signal),
    ]).then(([entityTypes, relationshipTypes]) => ({
      entityTypes,
      relationshipTypes,
    })),
  );
}
