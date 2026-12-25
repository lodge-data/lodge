import { describe, expect, it } from "vitest";
import { tenantPathSegment, tenantQueryPath } from "./tenantMeteringPaths";

describe("tenantPathSegment", () => {
  it("addresses a chosen tenant for a system admin", () => {
    expect(tenantPathSegment("/admin/tenant-usage", true, "t-1")).toBe(
      "/admin/tenant-usage/t-1",
    );
  });

  it("never puts a tenant id in the path for anyone else", () => {
    expect(tenantPathSegment("/admin/tenant-usage", false, "t-1")).toBe(
      "/admin/tenant-usage/self",
    );
  });
});

describe("tenantQueryPath", () => {
  it("filters by tenant for a system admin and keeps other params", () => {
    const params = new URLSearchParams({ since: "2026-10-01" });
    expect(tenantQueryPath("/admin/billing-reports", true, "t-1", params)).toBe(
      "/admin/billing-reports?since=2026-10-01&tenant_id=t-1",
    );
    expect(tenantQueryPath("/admin/tenant-quotas", true, "t-1")).toBe(
      "/admin/tenant-quotas?tenant_id=t-1",
    );
  });

  it("never sends a tenant id for anyone else", () => {
    const params = new URLSearchParams({ since: "2026-10-01" });
    expect(
      tenantQueryPath("/admin/billing-reports", false, "t-1", params),
    ).toBe("/admin/billing-reports/self?since=2026-10-01");
    expect(tenantQueryPath("/admin/tenant-quotas", false, "t-1")).toBe(
      "/admin/tenant-quotas/self",
    );
  });
});
