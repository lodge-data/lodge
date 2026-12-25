import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";

export interface TenantOption {
  id: string;
  name: string;
}

export interface AdminTenants {
  tenants: TenantOption[];
  /** Why the list is empty, when it is empty because the fetch failed. */
  error: string | null;
}

/** Tenant list for system-admin surfaces (GET /admin/tenants).
 *
 * Fetches only when `enabled` (callers gate on useIsSystemAdmin so
 * tenant-scoped admins never hit the 403). Several enterprise admin
 * pages still hand-roll this fetch; new callers should use this hook.
 *
 * A failed fetch is reported rather than swallowed: an empty tenant list and
 * a tenant list that could not be loaded look identical in a dropdown, and
 * the second one is a bug the operator needs to see.
 */
export function useAdminTenants(enabled: boolean): AdminTenants {
  const [tenants, setTenants] = useState<TenantOption[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let disposed = false;
    apiFetch<TenantOption[]>("/admin/tenants")
      .then((rows) => {
        if (disposed) return;
        setTenants(rows ?? []);
        setError(null);
      })
      .catch((cause) => {
        if (disposed) return;
        setTenants([]);
        setError(
          cause instanceof Error
            ? cause.message
            : defineSourceText("Failed to load tenants"),
        );
      });
    return () => {
      disposed = true;
    };
  }, [enabled]);

  return { tenants, error };
}
