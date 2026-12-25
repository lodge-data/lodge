import { useAdminAccess } from "@/hooks/useAdminAccess";

/** Whether the backend's require_system_admin admits the caller, as resolved by
 * GET /auth/me/admin-access. One source with the nav and route guard: the
 * client does not re-derive it from ``is_admin`` and ``tenant_id``. */
export function useIsSystemAdmin(): boolean {
  return useAdminAccess().access.systemAdmin;
}
