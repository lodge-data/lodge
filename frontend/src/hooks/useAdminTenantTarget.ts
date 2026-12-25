import { useState } from "react";

import { useOptionalActiveProject } from "@/hooks/useActiveProject";
import { useAdminTenants, type TenantOption } from "@/hooks/useAdminTenants";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useAuth } from "@/providers/AuthProvider";

export interface AdminTenantTarget {
  /** Tenants a system admin may pick from; empty for everyone else, who
   * only ever administers their own tenant. */
  tenants: TenantOption[];
  /** The tenant the page reads and writes, sent as X-Tenant-Id. Empty until
   * a system admin's tenant list has loaded (or when it is empty). */
  tenantId: string;
  setTenantId: (tenantId: string) => void;
  /** Why the system admin's tenant list could not be loaded. */
  error: string | null;
}

/** Which tenant a tenant self-service admin page (branding, SSO, SCIM,
 * custom domains) acts on.
 *
 * A system admin picks any tenant from GET /admin/tenants. Until they pick,
 * ``requestedTenantId`` (a ``?tenant_id=`` deep link) preselects it, then the
 * tenant of the project open in the header, so an admin working in a
 * customer's project administers that customer, not the first tenant in the
 * list. Anyone else administers their own tenant: the backend ignores
 * X-Tenant-Id from a tenant-bound caller and answers for their home tenant,
 * so the page targets it directly instead of fetching a list it would be
 * refused.
 */
export function useAdminTenantTarget(
  requestedTenantId: string | null,
): AdminTenantTarget {
  const isSystemAdmin = useIsSystemAdmin();
  const { user } = useAuth();
  const { tenants, error } = useAdminTenants(isSystemAdmin);
  const activeProjectTenantId = useOptionalActiveProject()?.tenant_id ?? null;
  const [pickedTenantId, setPickedTenantId] = useState("");

  if (!isSystemAdmin) {
    return {
      tenants: [],
      tenantId: user?.tenant_id ?? "",
      setTenantId: () => undefined,
      error: null,
    };
  }
  const tenantId =
    pickedTenantId ||
    tenants.find((tenant) => tenant.id === requestedTenantId)?.id ||
    tenants.find((tenant) => tenant.id === activeProjectTenantId)?.id ||
    tenants[0]?.id ||
    "";
  return { tenants, tenantId, setTenantId: setPickedTenantId, error };
}
