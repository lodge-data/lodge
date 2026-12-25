import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import {
  NO_ADMIN_ACCESS,
  adminAccessFromResponse,
  type AdminAccess,
  type AdminAccessResponse,
  type TenantCapability,
} from "@/modules/admin/adminAccess";
import { defineSourceText } from "@/lib/i18n";
import { adminPathAllowed } from "@/modules/admin/adminNav";
import { useAuth } from "@/providers/AuthProvider";

export type AdminAccessState =
  | { status: "loading"; access: AdminAccess }
  | { status: "ready"; access: AdminAccess }
  | { status: "error"; access: AdminAccess; error: string; retry: () => void };

// Resolved answer per signed-in user. Keyed by user id so signing in as
// someone else never reuses the previous principal's authority. apiFetch
// already coalesces concurrent GETs, so simultaneous mounts share a request.
const cache = new Map<string, AdminAccess>();

/** The caller's administrative authority from GET /auth/me/admin-access.
 *
 * While loading and on failure the access is NO_ADMIN_ACCESS: the admin UI
 * never shows a surface before the backend has said the caller may use it.
 * Failure is reported (with a retry) rather than collapsed into "no access",
 * so a transient error is not mistaken for a revoked grant.
 */
export function useAdminAccess({
  enabled = true,
}: { enabled?: boolean } = {}): AdminAccessState {
  const { user } = useAuth();
  const userId = enabled ? (user?.user_id ?? null) : null;
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<
    | { userId: string; access: AdminAccess }
    | { userId: string; error: string }
    | null
  >(null);

  useEffect(() => {
    if (!userId || cache.has(userId)) return;
    let cancelled = false;
    // This answer is cached by principal, so resolve it outside the selected
    // project's tenant scope. An explicit empty override prevents apiFetch
    // from inheriting X-Tenant-Id; tenant-bound users keep their home tenant.
    apiFetch<AdminAccessResponse>("/auth/me/admin-access", {
      headers: { "X-Tenant-Id": "" },
    })
      .then((response) => {
        const access = adminAccessFromResponse(response);
        cache.set(userId, access);
        if (!cancelled) setState({ userId, access });
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setState({
          userId,
          error:
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to load your admin access"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [userId, attempt]);

  const retry = useCallback(() => {
    setState(null);
    setAttempt((n) => n + 1);
  }, []);

  if (!userId) return { status: "ready", access: NO_ADMIN_ACCESS };
  const cached = cache.get(userId);
  if (cached) return { status: "ready", access: cached };
  if (state && state.userId === userId && "error" in state) {
    return {
      status: "error",
      access: NO_ADMIN_ACCESS,
      error: state.error,
      retry,
    };
  }
  return { status: "loading", access: NO_ADMIN_ACCESS };
}

/** In-page control gating: whether the caller holds a tenant capability, or
 * is a system admin. False until the access has resolved. */
export function useAdminCan(): {
  can: (capability: TenantCapability) => boolean;
  /** Passes require_administrator (see AdminAccess.administrator). */
  administrator: boolean;
  /** Whether a link to this admin path leads somewhere the caller may go. */
  canOpen: (path: string) => boolean;
  systemAdmin: boolean;
  /**
   * Whether the caller may put this capability in a role or grant a role
   * carrying it: the ceiling admin_roles enforces. An administrator holds
   * every capability, project-scoped ones included; anyone else holds what
   * their tenant roles carry.
   */
  mayConfer: (capability: string) => boolean;
} {
  const { access } = useAdminAccess();
  return {
    can: (capability) => access.capabilities.has(capability),
    mayConfer: (capability) =>
      access.administrator || access.capabilities.has(capability),
    canOpen: (path) => adminPathAllowed(path.split("?")[0], access),
    systemAdmin: access.systemAdmin,
    administrator: access.administrator,
  };
}
