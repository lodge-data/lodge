// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";

import { apiFetch, setApiEnvironmentContext } from "@/api/client";
import { TENANT_CAPABILITIES } from "@/modules/admin/adminAccess";
import { adminNavGroupsFor } from "@/modules/admin/adminNav";
import { useAdminAccess } from "./useAdminAccess";
import { useIsSystemAdmin } from "./useIsSystemAdmin";

const principal = vi.hoisted(() => ({
  user_id: "",
  is_admin: true,
  tenant_id: null as string | null,
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: principal }),
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot>;
let host: HTMLDivElement;
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  setApiEnvironmentContext(null);
  vi.unstubAllGlobals();
});

function Probe() {
  const state = useAdminAccess();
  const isSystemAdmin = useIsSystemAdmin();
  return (
    <>
      <output>{`${state.status}:${isSystemAdmin}`}</output>
      {adminNavGroupsFor(state.access).flatMap((group) =>
        group.entries.map((entry) => (
          <a key={entry.path} href={entry.path}>{entry.path}</a>
        )),
      )}
      {state.status === "error" && (
        <button onClick={state.retry}>Retry</button>
      )}
    </>
  );
}

async function mount(userId: string, tenantId: string | null = null) {
  principal.user_id = userId;
  principal.tenant_id = tenantId;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<Probe />));
}

/** Match the backend's system-admin predicate: a scoped request is not global. */
function authority(headers: Headers) {
  return {
    system_admin: principal.tenant_id === null && !headers.get("X-Tenant-Id"),
    administrator: true,
    tenant_capabilities: [...TENANT_CAPABILITIES],
    entitlements: { enterprise_admin: true },
    marking_operator: false,
  };
}

it("resolves global admin authority inside a project and preserves it on return to Admin", async () => {
  const requests: { path: string; headers: Headers }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path, init) => {
    const headers = new Headers(init.headers);
    requests.push({ path: String(path), headers });
    return Response.json(authority(headers));
  }));
  setApiEnvironmentContext({ projectId: "project-one", environmentId: null, tenantId: "tenant-one" });
  await mount("system-operator");
  expect(host.querySelector("output")?.textContent).toBe("ready:true");
  expect(host.querySelector('a[href="/admin/tenants"]')).not.toBeNull();

  // Ordinary project requests must retain their tenant scope.
  await apiFetch("/projects/project-one");
  expect(requests.at(-1)?.headers.get("X-Tenant-Id")).toBe("tenant-one");

  await act(async () => root.unmount());
  setApiEnvironmentContext(null);
  root = createRoot(host);
  await act(async () => root.render(<Probe />));
  expect(host.querySelector("output")?.textContent).toBe("ready:true");
  expect(host.querySelector('a[href="/admin/tenants"]')).not.toBeNull();
  expect(requests.filter((request) => request.path.endsWith("/auth/me/admin-access"))).toHaveLength(1);
});

it("keeps tenant administrators out of cross-tenant controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async (_path, init) =>
    Response.json(authority(new Headers(init.headers))),
  ));
  setApiEnvironmentContext({ projectId: "project-two", environmentId: null, tenantId: "tenant-two" });
  await mount("tenant-operator", "tenant-one");
  expect(host.querySelector("output")?.textContent).toBe("ready:false");
  expect(host.querySelector('a[href="/admin/tenants"]')).toBeNull();
  expect(host.querySelector('a[href="/admin/tenant-config"]')).not.toBeNull();
});

it("fails closed and retries the authority check without inheriting a project tenant", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "Unavailable" }, { status: 503 }))
    .mockImplementation(async (_path, init) => Response.json(authority(new Headers(init.headers))));
  vi.stubGlobal("fetch", fetch);
  setApiEnvironmentContext({ projectId: "project-three", environmentId: null, tenantId: "tenant-three" });
  await mount("retry-operator");
  expect(host.querySelector("output")?.textContent).toBe("error:false");
  expect(host.querySelector('a[href="/admin/tenants"]')).toBeNull();
  await act(async () => host.querySelector("button")!.click());
  expect(host.querySelector("output")?.textContent).toBe("ready:true");
});
