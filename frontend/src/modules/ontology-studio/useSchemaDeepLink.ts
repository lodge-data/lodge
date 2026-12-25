import { useEffect, useRef } from "react";

import type { StudioNavigatePayload } from "./api";

export function useSchemaDeepLink({
  payload,
  selectEntityType,
  selectRelationshipType,
}: {
  payload: StudioNavigatePayload | undefined;
  selectEntityType: (entityType: string) => void;
  selectRelationshipType: (relationshipType: string) => void;
}) {
  const appliedPayload = useRef(payload);

  useEffect(() => {
    if (payload === appliedPayload.current) return;
    appliedPayload.current = payload;
    if (payload?.entityType) selectEntityType(payload.entityType);
    if (payload?.relationshipType) {
      selectRelationshipType(payload.relationshipType);
    }
  }, [payload, selectEntityType, selectRelationshipType]);
}
