/**
 * Who may see an administrative surface.
 *
 * Every admin page, nav entry, dashboard tile, and in-page control answers to
 * one rule written in the same terms as its backend gate:
 *
 * - `systemOnly` mirrors `require_system_admin` (a cross-tenant operator).
 * - `anyOf` / `allOf` mirror `require_tenant_capability(...)`, resolved for the
 *   caller by `GET /auth/me/admin-access` with the backend's own predicates.
 *
 * Hook-free so the nav, the route guard, and their tests share it.
 */

/** Mirror of the backend's TENANT_CAPABILITIES (backend/core/authz/capabilities.py).
 * test_frontend_tenant_capability_mirror_contract.py fails when they drift. */
export const TENANT_CAPABILITIES = [
  "access.authority.manage",
  "access.check",
  "access.benchmarks.approve",
  "access.rules.read",
  "access.rules.write",
  "marking.authority.manage",
  "marking.vocabulary.read",
  "marking.vocabulary.write",
  "security.audit.manage",
  "security.audit.read",
  "tenant.administer",
  "tenant.asset.manage",
  "tenant.communication.manage",
  "tenant.credential.manage",
  "tenant.governance.manage",
  "tenant.integration.manage",
  "tenant.model_compute.manage",
  "tenant.ontology.manage",
  "tenant.pipeline.manage",
  "tenant.realtime.manage",
  "tenant.retention.manage",
  "tenant.settings.read",
  "tenant.settings.write",
  "tenant.user.manage",
  "tenant.user.read",
] as const;

export type TenantCapability = (typeof TENANT_CAPABILITIES)[number];

/** The per-surface plan entitlements GET /auth/me/admin-access reports: the
 *  deployment's plan narrowed by a self-serve organization's own plan.
 *  `audit_log` and `compliance` split those surfaces out of
 *  `enterprise_admin`, which every plan keeps for Billing & Usage. */
export const ADMIN_ENTITLEMENT_KEYS = [
  "sso",
  "scim",
  "audit_destinations",
  "lodge_ai_scoring",
  "enterprise_admin",
  "audit_log",
  "compliance",
] as const;

export type AdminEntitlementKey = (typeof ADMIN_ENTITLEMENT_KEYS)[number];

export type AdminAccessRule =
  | { kind: "systemOnly" }
  | { kind: "markingOperator" }
  | { kind: "anyOf"; capabilities: readonly TenantCapability[] }
  | { kind: "allOf"; capabilities: readonly TenantCapability[] };

export const systemOnly: AdminAccessRule = { kind: "systemOnly" };

/** Holds authority over some marking (its own authority rows; no capability). */
export const markingOperator: AdminAccessRule = { kind: "markingOperator" };

export const anyOf = (
  ...capabilities: [TenantCapability, ...TenantCapability[]]
): AdminAccessRule => ({ kind: "anyOf", capabilities });

export const allOf = (
  ...capabilities: [TenantCapability, ...TenantCapability[]]
): AdminAccessRule => ({ kind: "allOf", capabilities });

/** The caller's resolved administrative authority. */
export interface AdminAccess {
  systemAdmin: boolean;
  /** Passes ``require_administrator``: the admin-equivalent writes (identity,
   * mail and model routing, account takeover) that no tenant grant confers. */
  administrator: boolean;
  capabilities: ReadonlySet<string>;
  entitlements: Record<AdminEntitlementKey, boolean>;
  /** Clears, classifies, or declassifies for at least one marking. */
  markingOperator: boolean;
}

const entitlementsWhere = (
  held: (key: AdminEntitlementKey) => boolean,
): Record<AdminEntitlementKey, boolean> =>
  Object.fromEntries(
    ADMIN_ENTITLEMENT_KEYS.map((key) => [key, held(key)]),
  ) as Record<AdminEntitlementKey, boolean>;

/** Authority held by nobody: the answer while signed out or on failure. */
export const NO_ADMIN_ACCESS: AdminAccess = {
  systemAdmin: false,
  administrator: false,
  capabilities: new Set(),
  entitlements: entitlementsWhere(() => false),
  markingOperator: false,
};

/** Wire shape of GET /auth/me/admin-access. */
export interface AdminAccessResponse {
  system_admin: boolean;
  administrator: boolean;
  tenant_capabilities: string[];
  entitlements: Partial<Record<AdminEntitlementKey, boolean>> &
    Record<string, unknown>;
  marking_operator: boolean;
}

export function adminAccessFromResponse(
  response: AdminAccessResponse,
): AdminAccess {
  return {
    systemAdmin: response.system_admin,
    administrator: response.administrator,
    capabilities: new Set(response.tenant_capabilities),
    entitlements: entitlementsWhere(
      (key) => response.entitlements[key] === true,
    ),
    markingOperator: response.marking_operator,
  };
}

export function ruleAllows(
  rule: AdminAccessRule,
  access: AdminAccess,
): boolean {
  switch (rule.kind) {
    case "systemOnly":
      return access.systemAdmin;
    case "markingOperator":
      return access.markingOperator || access.systemAdmin;
    case "anyOf":
      return rule.capabilities.some((c) => access.capabilities.has(c));
    case "allOf":
      return rule.capabilities.every((c) => access.capabilities.has(c));
  }
}

/** A guarded surface: its rule plus an optional plan entitlement. */
export interface AdminSurfaceAccess {
  access: AdminAccessRule;
  /** Hidden when the deployment's plan lacks this entitlement. Orthogonal to
   * `access` (commercial plan vs authority). */
  requiredEntitlement?: AdminEntitlementKey;
}

export function surfaceAllows(
  surface: AdminSurfaceAccess,
  access: AdminAccess,
): boolean {
  return (
    ruleAllows(surface.access, access) &&
    (!surface.requiredEntitlement ||
      access.entitlements[surface.requiredEntitlement])
  );
}
