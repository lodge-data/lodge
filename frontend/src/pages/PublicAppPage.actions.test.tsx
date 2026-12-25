// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { PublicAppPage } from "./PublicAppPage";
import type { AppPreviewSessionOptions } from "@/modules/app-workspace/appPreviewSession";

const fixtures = vi.hoisted(() => ({
  link: `exapp_${"d".repeat(48)}`,
  attach: vi.fn(), open: vi.fn(), refresh: vi.fn(), exchange: vi.fn(), review: vi.fn(),
  network: { host: {}, views: [], retheme: vi.fn() },
}));
vi.mock("react-router-dom", () => ({ useParams: () => ({ token: fixtures.link }) }));
vi.mock("./publicAppSession", async (original) => ({ ...await original<typeof import("./publicAppSession")>(), openPublicApp: fixtures.open, refreshToken: fixtures.refresh }));
vi.mock("@/modules/app-workspace/appPreviewSession", () => ({ attachAppPreviewSession: fixtures.attach }));
vi.mock("@/modules/app-workspace/useAppEmbeddedNetworks", () => ({ useAppEmbeddedNetworks: () => fixtures.network }));
vi.mock("@/modules/app-workspace/publicOrganizationSignIn", async (original) => ({ ...await original<typeof import("@/modules/app-workspace/publicOrganizationSignIn")>(), exchangeOrganizationSession: fixtures.exchange }));
vi.mock("@/modules/app-workspace/PublicAppOperationReview", () => ({ PublicAppOperationReview: (props: unknown) => { fixtures.review(props); return null; } }));

const ENTITY = "00000000-0000-4000-8000-000000000101";
const RUN = "00000000-0000-4000-8000-000000000103";
const OTHER = "00000000-0000-4000-8000-000000000105";
const READY = { status: "ready", manifest: {
  name: "Permitted actions", revision: 1,
  bundle: { url: "/b", sha256: "x", integrity: "sha256-x" }, css: "",
  theme: { mode: "light", tone: "neutral", tokens: {} },
  routes: [{ method: "GET", path: "/ontology/entities/page" }],
  operation_routes: [{ method: "GET", path: "/ontology/operation-types" }, { method: "POST", path: "/ontology/operation-runs" }],
  access: { mode: "signed_in", sign_in_url: "https://accounts.example.test/sign-in", embed_origins: [] },
}, javascript: "export default null" };
let root: Root;
let node: HTMLDivElement;
async function settle() { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); }
async function mount() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  fixtures.attach.mockReturnValue(vi.fn());
  fixtures.exchange.mockResolvedValue({ status: "issued", credential: "lov_native" });
  fixtures.open.mockImplementation(async (session) => { session.token.current = "idp_reader"; return READY; });
  node = document.createElement("div"); document.body.append(node); root = createRoot(node);
  await act(async () => root.render(<PublicAppPage />));
  await settle();
  return fixtures.attach.mock.calls.at(-1)?.[0] as AppPreviewSessionOptions;
}
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove(); vi.unstubAllGlobals(); vi.clearAllMocks(); sessionStorage.clear(); localStorage.clear();
});

it("bypasses the frame cache for credential-bound operation reads, retaining ordinary read reuse", async () => {
  const session = await mount();
  const request = (path: unknown, method: unknown = "GET") => ({ type: "rpc" as const, id: 1, method: "api", args: { method, path } });
  expect(session.cacheRead?.(request("/ontology/operation-types"))).toBe(false);
  expect(session.cacheRead?.(request("/ontology/operation-runs", "POST"))).toBe(false);
  expect(session.cacheRead?.(request("/ontology/entities/page"))).toBe(true);
  expect(session.cacheRead?.(request("/ontology/entities/page", 12))).toBe(false);
});

it("keeps the ordinary native review selection stable while app code creates another proposal", async () => {
  const fetchImpl = vi.fn().mockResolvedValueOnce(Response.json({ id: RUN, status: "pending_approval" }))
    .mockResolvedValueOnce(Response.json({ id: OTHER, status: "pending_approval" }));
  vi.stubGlobal("fetch", fetchImpl);
  const session = await mount();
  if (!session.dispatch) throw new Error("expected public dispatcher");
  const request = { type: "rpc" as const, id: 1, method: "api", args: { method: "POST", path: "/ontology/operation-runs", body: { target_entity_id: ENTITY } } };
  await act(async () => { await session.dispatch!(request, new AbortController().signal); });
  expect(fixtures.review.mock.calls.at(-1)?.[0].selection.runId).toBe(RUN);
  await act(async () => { await session.dispatch!({ ...request, id: 2 }, new AbortController().signal); });
  expect(fixtures.review.mock.calls.at(-1)?.[0].selection.runId).toBe(RUN);
  expect(fixtures.attach).toHaveBeenCalledTimes(1);
  expect(fixtures.exchange).toHaveBeenCalledTimes(1);
  expect(fetchImpl).toHaveBeenCalledTimes(2);
  for (const [, init] of fetchImpl.mock.calls) expect(init.headers.Authorization).toBe("Bearer lov_native");
});

it("offers Lodge sign-in without replaying or forwarding a mutation when no actual Lodge user is present", async () => {
  const fetchImpl = vi.fn(); vi.stubGlobal("fetch", fetchImpl);
  const session = await mount();
  fixtures.exchange.mockResolvedValue({ status: "signed_out" });
  await act(async () => {
    await expect(session.dispatch!({ type: "rpc", id: 1, method: "api", args: { method: "POST", path: "/ontology/operation-runs", body: {} } }, new AbortController().signal)).rejects.toMatchObject({ status: 401 });
  });
  expect(fixtures.review.mock.calls.at(-1)?.[0].selection.runId).toBeNull();
  expect(fetchImpl).not.toHaveBeenCalled();
});
