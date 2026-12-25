import { ApiRequestError } from "@/api/response";

/** Whether loading this table's mappings failed because the caller cannot
 * read mapping status at all, as opposed to a real failure (network, 500,
 * validation). A capability denial on the project-scoped mapping list is a
 * 404 ("Project not found": the API never confirms a project to a caller
 * refused on it), a tenant-capability denial is a 403. Neither response confirms readable mapping status. */
export function isMappingReadPermissionDenied(err: unknown): boolean {
  return (
    err instanceof ApiRequestError && (err.status === 403 || err.status === 404)
  );
}

/** Which mapping-status banner the panel should show. Kept pure so the
 * "never show a false no-active-mapping when status is unknown" rule is
 * unit-testable without rendering the component. */
export function mappingStatusBannerKind(
  mappingStatusUnknown: boolean,
  activeMappingCount: number,
): "unknown" | "none-active" | "active" {
  if (mappingStatusUnknown) return "unknown";
  return activeMappingCount === 0 ? "none-active" : "active";
}
