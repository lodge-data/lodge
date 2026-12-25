// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAdminDashboardMetrics } from "./useAdminDashboardMetrics";
const api = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("@/api/client", () => ({
  apiFetch: api.fetch,
  ApiRequestError: class extends Error {},
}));
vi.mock("@/lib/i18n", () => ({
  useI18n: () => ({ t: (value: string) => value }),
}));
let result: ReturnType<typeof useAdminDashboardMetrics>;
function Harness({
  admin = true,
  audit = true,
}: {
  admin?: boolean;
  audit?: boolean;
}) {
  result = useAdminDashboardMetrics(admin, audit);
  return <output>{result.health?.counters.users ?? "pending"}</output>;
}
let root: Root;
let container: HTMLDivElement;
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  api.fetch.mockReset();
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
});

describe("admin dashboard metrics", () => {
  it("renders quick KPIs while audit is pending and reads saved verification instead of scanning", async () => {
    let finishAudit!: (value: unknown) => void;
    api.fetch.mockImplementation((path: string) => {
      if (path.includes("audit-chain"))
        return new Promise((resolve) => {
          finishAudit = resolve;
        });
      if (path.includes("health"))
        return Promise.resolve({ counters: { users: 42 } });
      if (path.includes("scheduled")) return Promise.resolve({ tasks: [] });
      return Promise.resolve({ users: [] });
    });
    await act(async () => root.render(<Harness />));
    expect(container.textContent).toBe("42");
    expect(result.loading).toBe(true);
    expect(api.fetch.mock.calls.map(([path]) => path)).toContain(
      "/admin/audit-chain/verifications?limit=1",
    );
    expect(api.fetch.mock.calls.map(([path]) => path)).not.toContain(
      "/admin/audit/verify",
    );
    await act(async () => finishAudit({ verifications: [] }));
    expect(result.loading).toBe(false);
    expect(result.auditChain).toBeNull();
  });

  it("retains successful metrics when a different request fails", async () => {
    api.fetch.mockImplementation((path: string) =>
      path.includes("health")
        ? Promise.resolve({ counters: { users: 19 } })
        : Promise.reject(new Error("temporarily unavailable")),
    );
    await act(async () => root.render(<Harness audit={false} />));
    expect(container.textContent).toBe("19");
    expect(result.errors).toHaveLength(2);
    expect(result.loading).toBe(false);
  });

  it("does not request system metrics before system-admin authority is established", async () => {
    await act(async () => root.render(<Harness admin={false} />));
    expect(api.fetch).not.toHaveBeenCalled();
    expect(result.systemPanelsForbidden).toBe(true);
  });
});
