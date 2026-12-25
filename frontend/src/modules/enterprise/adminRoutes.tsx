import { Route } from "react-router-dom";
import { lazyNamed } from "@/lazyNamed";

const AdminAuthentication = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminAuthentication"),
  "AdminAuthentication",
);
const AdminBillingReports = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminBillingReports"),
  "AdminBillingReports",
);
const AdminBranding = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminBranding"),
  "AdminBranding",
);
const AdminCostAttribution = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminCostAttribution"),
  "AdminCostAttribution",
);
const AdminCustomDomains = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminCustomDomains"),
  "AdminCustomDomains",
);
const AdminInvitations = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminInvitations"),
  "AdminInvitations",
);
const AdminScimMappings = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminScimMappings"),
  "AdminScimMappings",
);
const AdminTenantOidc = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminTenantOidc"),
  "AdminTenantOidc",
);
const AdminTenantQuotas = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminTenantQuotas"),
  "AdminTenantQuotas",
);
const AdminTenantSummary = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminTenantSummary"),
  "AdminTenantSummary",
);
const AdminTenantUsage = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminTenantUsage"),
  "AdminTenantUsage",
);
const AdminTenants = lazyNamed(
  () => import("@/modules/enterprise/admin/AdminTenants"),
  "AdminTenants",
);

export const ENTERPRISE_ADMIN_ROUTES = (
  <>
    <Route path="/admin/branding" element={<AdminBranding />} />
    <Route path="/admin/authentication" element={<AdminAuthentication />} />
    <Route path="/admin/tenant-sso" element={<AdminTenantOidc />} />
    <Route path="/admin/scim-mappings" element={<AdminScimMappings />} />
    <Route path="/admin/invitations" element={<AdminInvitations />} />
    <Route path="/admin/tenants" element={<AdminTenants />} />
    <Route path="/admin/custom-domains" element={<AdminCustomDomains />} />
    <Route path="/admin/billing-reports" element={<AdminBillingReports />} />
    <Route path="/admin/cost-attribution" element={<AdminCostAttribution />} />
    <Route path="/admin/billing-usage" element={<AdminTenantSummary />} />
    <Route path="/admin/tenant-summary" element={<AdminTenantSummary />} />
    <Route path="/admin/tenant-usage" element={<AdminTenantUsage />} />
    <Route path="/admin/tenant-quotas" element={<AdminTenantQuotas />} />
  </>
);
