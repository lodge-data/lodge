import type { EntityDetail, EntityProfileClaimGroup } from "./types";

export function sourcedClaimGroups(
  entity: Pick<EntityDetail, "profile">,
): EntityProfileClaimGroup[] {
  return (
    entity.profile?.claim_groups.filter((claim) => claim.evidence_count > 0) ??
    []
  );
}

export function relationshipTotal(
  entity: Pick<EntityDetail, "relationships" | "relationships_window">,
): number {
  return (
    entity.relationships_window?.total ??
    entity.relationships_window?.returned ??
    entity.relationships.length
  );
}
