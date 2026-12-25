import type { AssetKind } from "./api";
import type { WorkspaceFilters } from "./FilterBar";

export function withLibraryScope(
  filters: WorkspaceFilters,
  kinds: AssetKind[],
  entityTypes: string[] = [],
): WorkspaceFilters {
  return {
    ...filters,
    kinds,
    entityTypes,
    propertyFilters: kinds.includes("entity") ? filters.propertyFilters : {},
  };
}
