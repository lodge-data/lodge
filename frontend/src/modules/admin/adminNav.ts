import {
  IconActivity,
  IconAlertTriangle,
  IconArchive,
  IconBell,
  IconBolt,
  IconBook2,
  IconBroadcast,
  IconBrush,
  IconChartBar,
  IconCircuitDiode,
  IconClock,
  IconCoin,
  IconCpu,
  IconDatabaseExport,
  IconFileSearch,
  IconFolder,
  IconForms,
  IconGlobe,
  IconGauge,
  IconHeartbeat,
  IconLayoutDashboard,
  IconPuzzle,
  IconReport,
  IconScale,
  IconSearch,
  IconSettings,
  IconShieldCheck,
  IconTelescope,
  IconTimeline,
} from "@tabler/icons-react";
import {
  allOf,
  anyOf,
  surfaceAllows,
  systemOnly,
  TENANT_CAPABILITIES,
  type AdminAccess,
  type AdminSurfaceAccess,
} from "@/modules/admin/adminAccess";
import { ACCESS_ADMIN_NAV_GROUP } from "./adminAccessNav";
import { ENTERPRISE_ADMIN_NAV_GROUPS } from "@/modules/enterprise/adminNav";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface AdminNavEntry extends AdminSurfaceAccess {
  label: LocalizedText;
  description: LocalizedText;
  path: string;
  icon: React.ElementType;
}

export interface AdminNavGroup {
  title: LocalizedText;
  entries: AdminNavEntry[];
}

// The grouped layout is the source of truth for both the dashboard's
// section grid and the sidebar's nav. Adding
// a new admin route means adding one entry here.
export const ADMIN_NAV_GROUPS: AdminNavGroup[] = [
  {
    title: defineText("System"),
    entries: [
      {
        label: defineText("Integrations"),
        description: defineText(
          "Tenant-scoped credentials for third-party services",
        ),
        path: "/admin/integrations",
        access: anyOf(
          "tenant.settings.read",
          "tenant.communication.manage",
          "tenant.integration.manage",
        ),
        icon: IconPuzzle,
      },
      {
        label: defineText("System Health"),
        description: defineText(
          "Live dependency checks, uptime, runtime counters",
        ),
        path: "/admin/system",
        access: systemOnly,
        icon: IconActivity,
      },
      {
        label: defineText("Realtime"),
        description: defineText(
          "Realtime collaboration health + active connections by project",
        ),
        path: "/admin/realtime",
        access: systemOnly,
        icon: IconBolt,
      },
      {
        label: defineText("Backups"),
        description: defineText("Database snapshots and restore guidance"),
        path: "/admin/backups",
        access: systemOnly,
        icon: IconDatabaseExport,
      },
      {
        label: defineText("Disaster recovery"),
        description: defineText(
          "PITR readiness, WAL-G base-backup history, and restore-drill outcomes",
        ),
        path: "/admin/dr",
        access: systemOnly,
        icon: IconShieldCheck,
      },
      {
        label: defineText("Asset restore"),
        description: defineText(
          "Browse archived assets across kinds and restore them with one click",
        ),
        path: "/admin/asset-restore",
        access: anyOf("tenant.asset.manage"),
        icon: IconArchive,
      },
      {
        label: defineText("Branding"),
        description: defineText(
          "Organization name, logo, and colors on the login page and app",
        ),
        path: "/admin/branding",
        access: anyOf("tenant.settings.read"),
        icon: IconBrush,
      },
      {
        label: defineText("Custom domains"),
        description: defineText("Hostnames that resolve to this organization"),
        path: "/admin/custom-domains",
        access: anyOf("tenant.settings.read"),
        icon: IconGlobe,
      },
      {
        label: defineText("Config"),
        description: defineText("Runtime configuration and feature flags"),
        path: "/admin/config",
        access: systemOnly,
        icon: IconSettings,
      },
    ],
  },
  {
    title: defineText("Data"),
    entries: [
      {
        label: defineText("Projects"),
        description: defineText(
          "Create, edit, and manage projects across the team",
        ),
        path: "/admin/projects",
        access: anyOf("tenant.settings.read"),
        icon: IconFolder,
      },
      {
        label: defineText("Asset Health"),
        description: defineText(
          "Cross-project lineage exceptions and health task actions",
        ),
        path: "/admin/asset-health",
        access: anyOf("tenant.asset.manage"),
        icon: IconHeartbeat,
      },
      {
        label: defineText("Lineage Edge Types"),
        description: defineText("Typed vocabulary for asset lineage edges"),
        path: "/admin/edge-types",
        access: anyOf("tenant.ontology.manage"),
        icon: IconTimeline,
      },
      {
        label: defineText("Storage"),
        description: defineText("Per-project storage footprint"),
        path: "/admin/storage",
        access: anyOf("tenant.asset.manage"),
        icon: IconChartBar,
      },
      {
        label: defineText("Quality Rules"),
        description: defineText("Define and run data quality rules"),
        path: "/admin/quality-rules",
        access: anyOf("tenant.ontology.manage"),
        icon: IconShieldCheck,
      },
      {
        label: defineText("Tenant Config"),
        description: defineText(
          "Per-tenant model, budget, extraction, and BYO keys",
        ),
        path: "/admin/tenant-config",
        access: anyOf("tenant.settings.read"),
        icon: IconSettings,
      },
      {
        label: defineText("Glossary"),
        description: defineText("Shared terminology across the catalog"),
        path: "/admin/glossary",
        access: anyOf("tenant.asset.manage"),
        icon: IconBook2,
      },
      {
        label: defineText("Custom Fields"),
        description: defineText("Define schema extensions on assets"),
        path: "/admin/asset-custom-fields",
        access: anyOf("tenant.asset.manage"),
        icon: IconForms,
      },
    ],
  },
  {
    title: defineText("Operations"),
    entries: [
      {
        label: defineText("Asset Graph Runtime"),
        description: defineText(
          "Compute-asset registry, backfills, stale nodes, and retry queue",
        ),
        path: "/admin/assets",
        access: anyOf("tenant.asset.manage"),
        icon: IconCircuitDiode,
      },
      {
        label: defineText("Scheduled Tasks"),
        description: defineText("Cron jobs and their last-run state"),
        path: "/admin/scheduled-tasks",
        access: systemOnly,
        icon: IconClock,
      },
      {
        label: defineText("SLO Overview"),
        description: defineText(
          "Service-level objective tracking and burn rates",
        ),
        path: "/admin/slo",
        access: systemOnly,
        icon: IconGauge,
      },
      {
        label: defineText("Observability"),
        description: defineText(
          "Traces, metrics, and external observability links",
        ),
        path: "/admin/observability",
        access: systemOnly,
        icon: IconTelescope,
      },
      {
        label: defineText("Search"),
        description: defineText("Search index and reindex controls"),
        path: "/admin/search",
        access: anyOf("tenant.asset.manage"),
        icon: IconSearch,
      },
      {
        label: defineText("Alert Channels"),
        description: defineText(
          "Outbound webhook destinations for operational alerts",
        ),
        path: "/admin/alert-channels",
        access: anyOf("tenant.communication.manage"),
        icon: IconAlertTriangle,
      },
    ],
  },
  ACCESS_ADMIN_NAV_GROUP,
  {
    title: defineText("Compliance"),
    entries: [
      {
        label: defineText("Audit Log"),
        description: defineText("Hash-chained record of all admin actions"),
        path: "/admin/audit",
        access: anyOf("security.audit.read"),
        requiredEntitlement: "audit_log",
        icon: IconFileSearch,
      },
      {
        label: defineText("Audit Destinations"),
        description: defineText("Forward audit events to external SIEMs"),
        path: "/admin/audit-destinations",
        access: anyOf("security.audit.read"),
        requiredEntitlement: "audit_destinations",
        icon: IconBroadcast,
      },
      {
        label: defineText("Evidence"),
        description: defineText("SOC 2 / HIPAA aggregated controls snapshot"),
        path: "/admin/evidence",
        access: systemOnly,
        requiredEntitlement: "enterprise_admin",
        icon: IconReport,
      },
      {
        label: defineText("SOC 2 Controls"),
        description: defineText(
          "Per-control implementation status with evidence pointers",
        ),
        path: "/admin/compliance-controls",
        access: systemOnly,
        requiredEntitlement: "enterprise_admin",
        icon: IconShieldCheck,
      },
      {
        label: defineText("Security Review"),
        description: defineText(
          "Active service accounts, API keys, webhooks, share links, embed tokens, audit destinations",
        ),
        path: "/admin/security-review",
        access: anyOf("tenant.governance.manage"),
        requiredEntitlement: "compliance",
        icon: IconShieldCheck,
      },
      {
        label: defineText("Compliance Flags"),
        description: defineText("FERPA + ITAR/EAR per-project classification"),
        path: "/admin/compliance-flags",
        // The page lists projects through /admin/projects (tenant.settings.read).
        access: allOf("tenant.governance.manage", "tenant.settings.read"),
        requiredEntitlement: "compliance",
        icon: IconScale,
      },
      {
        label: defineText("Retention Policies"),
        description: defineText("Per-asset-kind archive-after schedules"),
        path: "/admin/retention-policies",
        access: anyOf("tenant.retention.manage"),
        icon: IconArchive,
      },
      {
        label: defineText("Broadcast"),
        description: defineText("Banner notice for signed-in users"),
        path: "/admin/broadcast",
        access: anyOf("tenant.communication.manage"),
        icon: IconBell,
      },
    ],
  },
  ...ENTERPRISE_ADMIN_NAV_GROUPS,
  {
    title: defineText("Cost"),
    entries: [
      {
        label: defineText("Model Usage"),
        description: defineText("LLM, embedding, token, and per-user spend"),
        path: "/admin/usage",
        access: anyOf("tenant.model_compute.manage"),
        icon: IconCoin,
      },
      {
        label: defineText("Model Compute"),
        description: defineText(
          "GPU runners and compute profiles for model runs",
        ),
        path: "/admin/model-compute",
        access: anyOf("tenant.model_compute.manage"),
        icon: IconCpu,
      },
    ],
  },
];

export const ADMIN_DASHBOARD_ENTRY: AdminNavEntry = {
  label: defineText("Dashboard"),
  description: defineText("Admin overview"),
  path: "/admin",
  icon: IconLayoutDashboard,
  // The dashboard is the admin area's landing page; who may enter the area
  // at all is adminAreaVisible below.
  access: anyOf(...TENANT_CAPABILITIES),
};

// Admin routes that are not nav entries (reached from links inside other
// pages, or kept as redirects). Every route under the admin layout needs a
// rule: AdminLayout denies a path that matches none.
// test_admin_route_rules (adminNav.test.ts) pins this against the route tables.
// Ontology launchers (and the legacy paths that redirect into them): they
// list the tenant's projects, then open a project workspace gated by project
// capabilities.
const ONTOLOGY_LAUNCHER_PATHS = [
  "/admin/ontology-studio",
  "/admin/ontology-vocabulary",
  "/admin/ontology-curation",
  "/admin/ontology-completeness",
  "/admin/entity-types",
  "/admin/relationship-types",
  "/admin/entity-resolution",
  "/admin/entity-graph-revisions",
  "/admin/ontology-fact-review",
  "/admin/ontology-snapshots",
  "/admin/ontology-owl",
  "/admin/ontology-migration",
];

// Read-only billing and usage views reached from Billing & Usage. They read
// the caller's own tenant through the /self routes (tenant.settings.read);
// quota writes stay system-only inside the page.
const ENTERPRISE_TENANT_USAGE_PATHS = [
  "/admin/billing-reports",
  "/admin/cost-attribution",
  "/admin/tenant-summary",
  "/admin/tenant-usage",
  "/admin/tenant-quotas",
];

export const ADMIN_UNLISTED_ROUTE_RULES: ReadonlyArray<
  AdminSurfaceAccess & { path: string }
> = [
  // Per-user notification subscriptions, under the Users page.
  {
    path: "/admin/users/:userId/notifications",
    access: allOf("tenant.user.read", "tenant.communication.manage"),
  },
  ...ONTOLOGY_LAUNCHER_PATHS.map((path) => ({
    path,
    access: anyOf("tenant.settings.read"),
  })),
  ...ENTERPRISE_TENANT_USAGE_PATHS.map((path) => ({
    path,
    access: anyOf("tenant.settings.read"),
    requiredEntitlement: "enterprise_admin" as const,
  })),
];

// Nav groups filtered for the caller's authority and the deployment's
// entitlements; groups left empty disappear.
export const adminNavGroupsFor = (access: AdminAccess): AdminNavGroup[] =>
  ADMIN_NAV_GROUPS.map((g) => ({
    ...g,
    entries: g.entries.filter((e) => surfaceAllows(e, access)),
  })).filter((g) => g.entries.length > 0);

/** Whether the caller may enter the admin area: some page there is theirs. */
export const adminAreaVisible = (access: AdminAccess): boolean =>
  adminNavGroupsFor(access).length > 0;

// ":param" segments match exactly one path segment.
const routePattern = (path: string): RegExp =>
  new RegExp(
    `^${path
      .split("/")
      .map((segment) =>
        segment.startsWith(":")
          ? "[^/]+"
          : segment.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
      )
      .join("/")}(?:/.*)?$`,
  );

const ADMIN_ROUTE_RULES: ReadonlyArray<
  AdminSurfaceAccess & { path: string; pattern: RegExp; depth: number }
> = [
  ...ADMIN_NAV_GROUPS.flatMap((g) => g.entries),
  ...ADMIN_UNLISTED_ROUTE_RULES,
]
  .map((rule) => ({
    ...rule,
    pattern: routePattern(rule.path),
    depth: rule.path.split("/").length,
  }))
  // Most specific first, so /admin/users/:id/notifications answers before
  // /admin/users.
  .sort((a, b) => b.depth - a.depth);

/** The rule governing an admin pathname, or null when none does. */
export const adminRouteRuleFor = (
  pathname: string,
): AdminSurfaceAccess | null => {
  if (pathname === ADMIN_DASHBOARD_ENTRY.path) return ADMIN_DASHBOARD_ENTRY;
  return ADMIN_ROUTE_RULES.find((rule) => rule.pattern.test(pathname)) ?? null;
};

/** Whether the caller may open ``pathname``. A path with no rule is denied:
 * a new admin route must declare who it is for. */
export const adminPathAllowed = (
  pathname: string,
  access: AdminAccess,
): boolean => {
  const rule = adminRouteRuleFor(pathname);
  return rule !== null && surfaceAllows(rule, access);
};
