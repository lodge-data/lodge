import { toast } from "sonner";

import { serializePropertyFilterParams } from "@/lib/propertyFilterParams";
import type { WorkspaceFilters } from "./FilterBar";
import type { SortDirection, SortField } from "./api";
import type { GroupBy, SavedViewDraft } from "./savedViews";

interface SaveViewArgs {
  savedViews: { add: (draft: SavedViewDraft) => Promise<unknown> };
  filters: WorkspaceFilters;
  sort: SortField;
  direction: SortDirection;
  groupBy: GroupBy;
  promptLabel: string;
  successMessage: string;
  errorMessage: string;
}

export function saveProjectWorkspaceView({
  savedViews,
  filters,
  sort,
  direction,
  groupBy,
  promptLabel,
  successMessage,
  errorMessage,
}: SaveViewArgs): void {
  const name = window.prompt(promptLabel)?.trim();
  if (!name) return;
  void savedViews
    .add({
      name,
      kinds: filters.kinds,
      freshness: filters.freshness,
      qualityStatuses: filters.qualityStatuses,
      ownerId: filters.ownerId,
      tags: filters.tags,
      includeArchived: filters.includeArchived,
      allStrata: filters.allStrata,
      liveOnly: filters.liveOnly,
      entityTypes: filters.entityTypes,
      propFilters: serializePropertyFilterParams(filters.propertyFilters),
      sort,
      direction,
      groupBy,
      visibility: "project",
    })
    .then(() => toast.success(successMessage))
    .catch((error: unknown) =>
      toast.error(error instanceof Error ? error.message : errorMessage),
    );
}
