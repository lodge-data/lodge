import {
  IconBuilding,
  IconChartBar,
  IconShieldCheck,
} from "@tabler/icons-react";
import { anyOf, systemOnly } from "@/modules/admin/adminAccess";
import type { AdminNavGroup } from "@/modules/admin/adminNav";
import { defineText } from "@/lib/i18n";

export const ENTERPRISE_ADMIN_NAV_GROUPS: AdminNavGroup[] = [
  {
    title: defineText("Enterprise"),
    entries: [
      {
        label: defineText("Tenants"),
        description: defineText(
          "Provision tenants and manage their branding, domains, settings, and lifecycle",
        ),
        path: "/admin/tenants",
        access: systemOnly,
        icon: IconBuilding,
        requiredEntitlement: "enterprise_admin",
      },
      {
        label: defineText("Authentication"),
        description: defineText(
          "SSO, invitations, SCIM provisioning, and sign-in policy",
        ),
        path: "/admin/authentication",
        access: systemOnly,
        icon: IconShieldCheck,
        requiredEntitlement: "enterprise_admin",
      },
      {
        label: defineText("Billing & Usage"),
        description: defineText(
          "Tenant usage, limits, billing export, and project attribution",
        ),
        path: "/admin/billing-usage",
        access: anyOf("tenant.settings.read"),
        icon: IconChartBar,
        requiredEntitlement: "enterprise_admin",
      },
    ],
  },
];
