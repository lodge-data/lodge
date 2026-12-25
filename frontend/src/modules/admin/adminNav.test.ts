import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { sourceText } from "@/lib/i18n";
import {
  TENANT_CAPABILITIES,
  type AdminAccess,
  type AdminEntitlementKey,
} from "./adminAccess";
import {
  adminAreaVisible,
  adminNavGroupsFor,
  adminPathAllowed,
  adminRouteRuleFor,
} from "./adminNav";

const SYSTEM_ONLY_PATHS = [
  "/admin/free-requests",
  "/admin/providers",
  "/admin/tenants",
  "/admin/authentication",
  "/admin/config",
  "/admin/backups",
  "/admin/dr",
];

const AUDIT_DESTINATIONS_PATH = "/admin/audit-destinations";

const ALL_ENTITLEMENTS: Record<AdminEntitlementKey, boolean> = {
  sso: true,
  scim: true,
  audit_destinations: true,
  lodge_ai_scoring: true,
  enterprise_admin: true,
  audit_log: true,
  compliance: true,
};

const BUSINESS_ENTITLEMENTS: Record<AdminEntitlementKey, boolean> = {
  sso: false,
  scim: false,
  audit_destinations: false,
  lodge_ai_scoring: false,
  enterprise_admin: false,
  audit_log: false,
  compliance: false,
};

// A self-serve organization on an Enterprise deployment: its plan narrows
// the deployment's entitlements (backend/modules/billing/plan_features.py).
const STARTER_ENTITLEMENTS: Record<AdminEntitlementKey, boolean> = {
  ...ALL_ENTITLEMENTS,
  sso: false,
  scim: false,
  audit_destinations: false,
  audit_log: false,
  compliance: false,
};

const GROWTH_ENTITLEMENTS: Record<AdminEntitlementKey, boolean> = {
  ...ALL_ENTITLEMENTS,
  compliance: false,
};

const PLAN_GATED_PATHS = {
  growth: [
    "/admin/tenant-sso",
    "/admin/scim-mappings",
    "/admin/invitations",
    "/admin/audit",
    AUDIT_DESTINATIONS_PATH,
  ],
  enterprise: ["/admin/security-review", "/admin/compliance-flags"],
};

// The Enterprise operator/compliance suite: hidden on Business even for
// a system admin (the customer admin of a dedicated Business box).
const ENTERPRISE_ADMIN_PATHS = [
  "/admin/tenants",
  "/admin/authentication",
  "/admin/billing-usage",
  "/admin/audit",
  "/admin/evidence",
  "/admin/compliance-controls",
  "/admin/security-review",
  "/admin/compliance-flags",
];

const accessWith = (
  overrides: Omit<Partial<AdminAccess>, "capabilities"> & {
    capabilities?: Iterable<string>;
  },
): AdminAccess => ({
  systemAdmin: overrides.systemAdmin ?? false,
  administrator: overrides.administrator ?? false,
  markingOperator: overrides.markingOperator ?? false,
  capabilities: new Set(overrides.capabilities ?? []),
  entitlements: overrides.entitlements ?? ALL_ENTITLEMENTS,
});

// An is_admin principal holds every tenant capability (has_tenant_capability
// short-circuits); only a NULL-tenant one is also a system admin.
const SYSTEM_ADMIN = accessWith({
  systemAdmin: true,
  capabilities: TENANT_CAPABILITIES,
});
const TENANT_ADMIN = accessWith({ capabilities: TENANT_CAPABILITIES });
const BUSINESS_SYSTEM_ADMIN = accessWith({
  systemAdmin: true,
  capabilities: TENANT_CAPABILITIES,
  entitlements: BUSINESS_ENTITLEMENTS,
});
const USER_READER = accessWith({ capabilities: ["tenant.user.read"] });
const NOBODY = accessWith({});

function pathsOf(access: AdminAccess): string[] {
  return adminNavGroupsFor(access).flatMap((group) =>
    group.entries.map((entry) => entry.path),
  );
}

describe("adminNavGroupsFor", () => {
  it("shows a Starter organization billing but no plan-gated surface", () => {
    const paths = pathsOf(
      accessWith({
        capabilities: TENANT_CAPABILITIES,
        entitlements: STARTER_ENTITLEMENTS,
      }),
    );
    expect(paths).toContain("/admin/billing-usage");
    for (const gated of [
      ...PLAN_GATED_PATHS.growth,
      ...PLAN_GATED_PATHS.enterprise,
    ]) {
      expect(paths).not.toContain(gated);
    }
  });

  it("shows a Growth organization SSO, SCIM and audit but not compliance", () => {
    const paths = pathsOf(
      accessWith({
        capabilities: TENANT_CAPABILITIES,
        entitlements: GROWTH_ENTITLEMENTS,
      }),
    );
    for (const included of PLAN_GATED_PATHS.growth) {
      expect(paths).toContain(included);
    }
    for (const gated of PLAN_GATED_PATHS.enterprise) {
      expect(paths).not.toContain(gated);
    }
  });

  it("hides operator-only pages from a tenant admin", () => {
    const paths = pathsOf(TENANT_ADMIN);
    for (const systemOnly of SYSTEM_ONLY_PATHS) {
      expect(paths).not.toContain(systemOnly);
    }
  });

  it("shows those pages to a system admin", () => {
    const paths = pathsOf(SYSTEM_ADMIN);
    for (const systemOnly of SYSTEM_ONLY_PATHS) {
      expect(paths).toContain(systemOnly);
    }
  });

  it("gives a tenant admin asset restore and the tenant pages", () => {
    const paths = pathsOf(TENANT_ADMIN);
    expect(paths).toContain("/admin/asset-restore");
    expect(paths).toContain("/admin/branding");
    expect(paths).toContain("/admin/custom-domains");
    expect(paths).toContain("/admin/tenant-sso");
    expect(paths).toContain("/admin/scim-mappings");
    expect(paths).toContain("/admin/integrations");
    expect(paths).toContain("/admin/projects");
    expect(paths).toContain("/admin/users");
  });

  it("gives a tenant admin the governance and asset-footprint pages", () => {
    const paths = pathsOf(TENANT_ADMIN);
    for (const path of [
      "/admin/asset-health",
      "/admin/storage",
      "/admin/security-review",
      "/admin/compliance-flags",
    ]) {
      expect(paths).toContain(path);
      expect(adminPathAllowed(path, TENANT_ADMIN)).toBe(true);
    }
  });

  it("opens those pages to the matching grant holder and nobody else", () => {
    const governance = accessWith({
      capabilities: ["tenant.governance.manage"],
    });
    expect(pathsOf(governance)).toEqual(["/admin/security-review"]);
    // Compliance Flags lists projects through /admin/projects, so it opens
    // only to a governance holder who may also read tenant settings.
    const governanceWithProjects = accessWith({
      capabilities: ["tenant.governance.manage", "tenant.settings.read"],
    });
    expect(
      adminPathAllowed("/admin/compliance-flags", governanceWithProjects),
    ).toBe(true);
    const assets = accessWith({ capabilities: ["tenant.asset.manage"] });
    for (const path of ["/admin/asset-health", "/admin/storage"]) {
      expect(adminPathAllowed(path, assets)).toBe(true);
      expect(adminPathAllowed(path, governance)).toBe(false);
      expect(adminPathAllowed(path, USER_READER)).toBe(false);
    }
  });

  it("keeps the enterprise-only governance pages off a Business tenant admin", () => {
    const business = accessWith({
      capabilities: TENANT_CAPABILITIES,
      entitlements: BUSINESS_ENTITLEMENTS,
    });
    const paths = pathsOf(business);
    expect(paths).not.toContain("/admin/security-review");
    expect(paths).not.toContain("/admin/compliance-flags");
    expect(paths).toContain("/admin/storage");
    expect(paths).toContain("/admin/asset-health");
  });

  it("shows a grant holder exactly the pages the grant covers", () => {
    expect(pathsOf(USER_READER).sort()).toEqual(
      ["/admin/access-control", "/admin/groups", "/admin/guests", "/admin/users"].sort(),
    );
  });

  it("shows nothing to a caller with no administrative authority", () => {
    expect(pathsOf(NOBODY)).toEqual([]);
  });

  it("shows a tenant admin only the tenant-readable Enterprise entry", () => {
    const enterprise = adminNavGroupsFor(TENANT_ADMIN).find(
      (group) => sourceText(group.title) === "Enterprise",
    );
    expect(enterprise?.entries.map((entry) => entry.path)).toEqual([
      "/admin/billing-usage",
    ]);
  });

  it("drops a group whose entries are all operator-only", () => {
    const groupTitles = adminNavGroupsFor(USER_READER).map((group) =>
      sourceText(group.title),
    );
    expect(groupTitles).not.toContain("Enterprise");
  });

  it("opens audit, model usage, and billing to exactly their capabilities", () => {
    const cases: Array<[string, string]> = [
      ["/admin/audit", "security.audit.read"],
      ["/admin/usage", "tenant.model_compute.manage"],
      ["/admin/model-compute", "tenant.model_compute.manage"],
      ["/admin/billing-usage", "tenant.settings.read"],
    ];
    for (const [path, capability] of cases) {
      const holder = accessWith({ capabilities: [capability] });
      expect(pathsOf(holder)).toContain(path);
      expect(pathsOf(USER_READER)).not.toContain(path);
      expect(pathsOf(NOBODY)).not.toContain(path);
    }
  });

  it("keeps the audit log behind the enterprise entitlement for tenant admins", () => {
    const businessTenantAdmin = accessWith({
      capabilities: TENANT_CAPABILITIES,
      entitlements: BUSINESS_ENTITLEMENTS,
    });
    expect(pathsOf(TENANT_ADMIN)).toContain("/admin/audit");
    expect(pathsOf(businessTenantAdmin)).not.toContain("/admin/audit");
    expect(pathsOf(businessTenantAdmin)).not.toContain("/admin/billing-usage");
  });

  it("renders the Enterprise group for a system admin", () => {
    const groupTitles = adminNavGroupsFor(SYSTEM_ADMIN).map((group) =>
      sourceText(group.title),
    );
    expect(groupTitles).toContain("Enterprise");
  });

  it("hides entitlement-gated pages when the entitlement is off", () => {
    const paths = pathsOf(BUSINESS_SYSTEM_ADMIN);
    expect(paths).not.toContain(AUDIT_DESTINATIONS_PATH);
    for (const enterpriseOnly of ENTERPRISE_ADMIN_PATHS) {
      expect(paths).not.toContain(enterpriseOnly);
    }
  });

  it("shows entitlement-gated pages when the entitlement is on", () => {
    const paths = pathsOf(SYSTEM_ADMIN);
    expect(paths).toContain(AUDIT_DESTINATIONS_PATH);
    for (const enterpriseOnly of ENTERPRISE_ADMIN_PATHS) {
      expect(paths).toContain(enterpriseOnly);
    }
  });

  it("keeps Config and Providers for a Business system admin", () => {
    const paths = pathsOf(BUSINESS_SYSTEM_ADMIN);
    expect(paths).toContain("/admin/config");
    expect(paths).toContain("/admin/providers");
    expect(paths).toContain("/admin/models");
  });
});

describe("marking operators", () => {
  it("admits someone whose only authority is over a marking", () => {
    const operator = accessWith({ markingOperator: true });
    expect(adminAreaVisible(operator)).toBe(true);
    expect(pathsOf(operator)).toEqual(["/admin/clearances"]);
    expect(adminPathAllowed("/admin/clearances", operator)).toBe(true);
  });

  it("hides Clearances from an admin who operates no marking", () => {
    expect(pathsOf(TENANT_ADMIN)).not.toContain("/admin/clearances");
  });
  it("lets a system operator choose a tenant without claiming marking authority", () => {
    expect(SYSTEM_ADMIN.markingOperator).toBe(false);
    expect(adminPathAllowed("/admin/clearances", SYSTEM_ADMIN)).toBe(true);
  });

  it("admits marking configuration grants without broad policy administration", () => {
    for (const capability of [
      "marking.vocabulary.read",
      "marking.vocabulary.write",
      "marking.authority.manage",
    ]) {
      const scoped = accessWith({ capabilities: [capability] });
      expect(adminPathAllowed("/admin/access-control", scoped)).toBe(true);
      expect(adminPathAllowed("/admin/clearances", scoped)).toBe(false);
      expect(scoped.capabilities.has("access.rules.read")).toBe(false);
    }
  });
});

describe("adminAreaVisible", () => {
  it("admits anyone who administers some page", () => {
    expect(adminAreaVisible(SYSTEM_ADMIN)).toBe(true);
    expect(adminAreaVisible(TENANT_ADMIN)).toBe(true);
    expect(adminAreaVisible(USER_READER)).toBe(true);
  });

  it("refuses a caller with no administrative authority", () => {
    expect(adminAreaVisible(NOBODY)).toBe(false);
  });

  it("refuses a grant that covers no admin page", () => {
    expect(
      adminAreaVisible(
        accessWith({ capabilities: ["tenant.pipeline.manage"] }),
      ),
    ).toBe(false);
  });
});

describe("adminPathAllowed", () => {
  it("denies operator-only paths to a tenant admin (exact and nested)", () => {
    for (const systemOnly of SYSTEM_ONLY_PATHS) {
      expect(adminPathAllowed(systemOnly, TENANT_ADMIN)).toBe(false);
      expect(adminPathAllowed(`${systemOnly}/detail`, TENANT_ADMIN)).toBe(
        false,
      );
      expect(adminPathAllowed(systemOnly, SYSTEM_ADMIN)).toBe(true);
    }
  });

  it("keeps deployment operator pages from tenant admins", () => {
    for (const path of ["/admin/system", "/admin/realtime"]) {
      expect(adminPathAllowed(path, TENANT_ADMIN)).toBe(false);
      expect(adminPathAllowed(path, SYSTEM_ADMIN)).toBe(true);
    }
  });

  it("opens invitations to a tenant user manager on an Enterprise plan only", () => {
    const manager = accessWith({ capabilities: ["tenant.user.manage"] });
    expect(adminPathAllowed("/admin/invitations", manager)).toBe(true);
    expect(pathsOf(manager)).toContain("/admin/invitations");
    expect(adminPathAllowed("/admin/invitations", USER_READER)).toBe(false);
    expect(
      adminPathAllowed(
        "/admin/invitations",
        accessWith({
          capabilities: ["tenant.user.manage"],
          entitlements: BUSINESS_ENTITLEMENTS,
        }),
      ),
    ).toBe(false);
  });

  it("opens the read-only billing and usage views to tenant.settings.read", () => {
    const reader = accessWith({ capabilities: ["tenant.settings.read"] });
    for (const path of [
      "/admin/billing-usage",
      "/admin/tenant-summary",
      "/admin/tenant-usage",
      "/admin/tenant-quotas",
      "/admin/billing-reports",
      "/admin/cost-attribution",
    ]) {
      expect(adminPathAllowed(path, reader)).toBe(true);
      expect(adminPathAllowed(path, TENANT_ADMIN)).toBe(true);
      expect(adminPathAllowed(path, USER_READER)).toBe(false);
      expect(adminPathAllowed(path, BUSINESS_SYSTEM_ADMIN)).toBe(false);
    }
  });

  it("answers a nested route by its own rule, not its parent's", () => {
    const notifications = "/admin/users/1234/notifications";
    expect(adminPathAllowed("/admin/users", USER_READER)).toBe(true);
    expect(adminPathAllowed(notifications, USER_READER)).toBe(false);
    expect(
      adminPathAllowed(
        notifications,
        accessWith({
          capabilities: ["tenant.user.read", "tenant.communication.manage"],
        }),
      ),
    ).toBe(true);
  });

  it("denies a path no rule covers", () => {
    expect(adminRouteRuleFor("/admin/not-a-page")).toBeNull();
    expect(adminPathAllowed("/admin/not-a-page", SYSTEM_ADMIN)).toBe(false);
  });

  it("keeps the dashboard open to every admin-area caller", () => {
    expect(adminPathAllowed("/admin", USER_READER)).toBe(true);
    expect(adminPathAllowed("/admin", TENANT_ADMIN)).toBe(true);
  });

  it("flags the enterprise admin suite on Business", () => {
    for (const path of ENTERPRISE_ADMIN_PATHS) {
      expect(adminPathAllowed(path, BUSINESS_SYSTEM_ADMIN)).toBe(false);
      expect(adminPathAllowed(path, SYSTEM_ADMIN)).toBe(true);
    }
  });
});

describe("admin route rules cover every admin route", () => {
  // Default-deny makes a missing rule a dead page rather than a leak; this
  // keeps it from becoming either.
  const routeFiles = [
    "src/AdminRouteEntries.tsx",
    "src/modules/enterprise/adminRoutes.tsx",
  ];
  const adminRoutePaths = routeFiles.flatMap((file) => {
    const source = readFileSync(resolve(process.cwd(), file), "utf8");
    return [...source.matchAll(/path="(\/admin[^"]*)"/g)].map((m) => m[1]);
  });

  it("finds the route tables", () => {
    expect(adminRoutePaths.length).toBeGreaterThan(40);
  });

  it.each(adminRoutePaths)("%s has an access rule", (path) => {
    const concrete = path.replace(/:[^/]+/g, "sample-id");
    expect(adminRouteRuleFor(concrete)).not.toBeNull();
  });
});
