import { useMemo } from "react";

import { useProjectEntityTypes } from "@/modules/ontology-studio/useProjectEntityTypes";
import type { RelationshipMappingDraft } from "./mappingDraftRelationships";

/** The patch that sets a row's source column back to holding identifier values. */
export const NO_SOURCE_RECORDS: Pick<
  RelationshipMappingDraft,
  "source_record_entity_type" | "source_record_project_id"
> = { source_record_entity_type: null, source_record_project_id: null };

export interface SourceRecordKinds {
  kinds: string[];
  loading: boolean;
  error: string | null;
}

/**
 * The kinds of record a source column can hold ids of in one project: its
 * active entity types, read on that project's Main. A null ``projectId`` (the
 * column holds identifier values) reads nothing.
 */
export function useSourceRecordKinds(projectId: string | null): SourceRecordKinds {
  const types = useProjectEntityTypes(projectId);
  const kinds = useMemo(
    () =>
      types.rows
        .filter((type) => type.deprecated_at === null)
        .map((type) => type.name)
        .sort(),
    [types.rows],
  );
  return { kinds, loading: types.loading, error: types.error };
}
