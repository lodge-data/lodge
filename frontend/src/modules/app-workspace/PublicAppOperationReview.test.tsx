// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiFetch, ApiRequestError } from "@/api/client";
import { apiEnvironmentHeaders, getApiEnvironmentContext, setApiEnvironmentContext } from "@/api/environmentContext";
import { PublicAppOperationReview } from "./PublicAppOperationReview";
import { createPublicAppTransport } from "./publicAppBridge";

vi.mock("@/api/client", async (original) => ({ ...await original<typeof import("@/api/client")>(), apiFetch: vi.fn() }));
vi.mock("@/components/ui/deferred-toaster", () => ({ DeferredToaster: () => null }));
const card = vi.hoisted(() => vi.fn());
vi.mock("@/modules/approvals/OperationReviewCard", () => ({ OperationReviewCard: ({ run }: { run: { id: string; parameters: unknown } }) => {
  useEffect(() => { card(run); }, [run]);
  return <div data-native-review>{JSON.stringify(run.parameters)}</div>;
} }));

const LINK = `exapp_${"c".repeat(48)}`;
const RUN = "00000000-0000-4000-8000-000000000103";
const PROJECT = "00000000-0000-4000-8000-000000000104";
const TENANT = "00000000-0000-4000-8000-000000000106";
let root: Root;
let node: HTMLDivElement;
let source: HTMLDivElement;

async function settle() { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); }
async function mount(publicBody: unknown = { id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: null }) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div"); document.body.append(node);
  source = document.createElement("div"); document.body.append(source);
  const fetchImpl = vi.fn(async () => publicBody instanceof Response ? publicBody : Response.json(publicBody));
  const transport = createPublicAppTransport({ token: LINK, visitorId: null, routes: [],
    operationRoutes: [{ method: "GET", path: "/ontology/operation-runs/{run_id}" }],
    operationCredentials: { acquire: async () => "lov_writer", invalidate: vi.fn() },
    fetchImpl: fetchImpl as typeof fetch });
  root = createRoot(node);
  await act(async () => root.render(<PublicAppOperationReview publication={LINK}
    selection={{ runId: RUN, sequence: 1 }} transport={transport} onClose={vi.fn()} />));
  await settle();
  return { fetchImpl, transport };
}

afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove(); source?.remove(); document.querySelectorAll('[data-radix-portal]').forEach((el) => el.remove());
  vi.clearAllMocks(); setApiEnvironmentContext(null); vi.unstubAllGlobals();
});

describe("first-party public app review", () => {
  it("resolves the app's project, then reads the native card with the ordinary session", async () => {
    vi.mocked(apiFetch).mockResolvedValue({ id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: null, status: "pending_output_review", parameters: { subject: "Native permitted value" } });
    const { fetchImpl } = await mount({ id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: null, parameters: { subject: "App reader value" } });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(apiFetch).toHaveBeenCalledWith(`/ontology/operation-runs/${RUN}?project_id=${PROJECT}`, expect.objectContaining({ signal: expect.any(AbortSignal) }));
    const init = vi.mocked(apiFetch).mock.calls[0][1];
    expect(init?.headers).toBeUndefined();
    expect(init?.method).toBeUndefined();
    expect(card).toHaveBeenCalledWith(expect.objectContaining({ parameters: { subject: "Native permitted value" } }));
    expect(document.body.textContent).not.toContain("App reader value");
    expect(getApiEnvironmentContext()).toEqual({ projectId: PROJECT, tenantId: TENANT, environmentId: null });
    const headers = apiEnvironmentHeaders();
    expect(headers.get("X-Tenant-Id")).toBe(TENANT);
    expect(headers.get("X-Lodge-Project-Id")).toBe(PROJECT);
    expect(headers.has("X-Lodge-Branch-Id")).toBe(false);
  });

  it("requires normal Lodge sign-in and never substitutes an app bearer for native review", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new ApiRequestError({ status: 401, message: "Signed out" }));
    const { fetchImpl } = await mount();
    expect(document.body.textContent).toContain("Use your Lodge account");
    expect(document.body.textContent).toContain("Sign in to review this action");
    expect(document.querySelector('a[href^="/login?"]')?.getAttribute("href"))
      .toBe(`/login?${new URLSearchParams({ next: `/a/${LINK}` })}`);
    expect(card).not.toHaveBeenCalled();
    expect(apiFetch).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("does not borrow the app payload when the native reader is denied", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new ApiRequestError({ status: 403, message: "This action is not available" }));
    await mount({ id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: null, parameters: { secret: "App result" } });
    expect(card).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("App result");
    expect(document.body.textContent).toContain("This action is not available");
  });

  it("does not native-fetch a uniformly hidden public run after a review refusal", async () => {
    await mount(Response.json({ detail: "Not found" }, { status: 404 }));
    expect(apiFetch).not.toHaveBeenCalled();
    expect(card).not.toHaveBeenCalled();
  });

  it("refuses a substituted run before any native request", async () => {
    await mount({ id: "00000000-0000-4000-8000-000000000199", project_id: PROJECT, tenant_id: TENANT, project_branch_id: null });
    expect(apiFetch).not.toHaveBeenCalled();
    expect(card).not.toHaveBeenCalled();
  });

  it("refuses a native response associated with a different project", async () => {
    vi.mocked(apiFetch).mockResolvedValue({ id: RUN, project_id: "00000000-0000-4000-8000-000000000199", tenant_id: TENANT, project_branch_id: null, status: "pending_approval", parameters: {} });
    await mount();
    expect(card).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("This action is not available");
  });

  it.each([
    { id: RUN, project_id: PROJECT, project_branch_id: null },
    { id: RUN, project_id: PROJECT, tenant_id: "not-a-tenant", project_branch_id: null },
    { id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: RUN },
  ])("refuses unknown, malformed or non-Main trusted scope %j", async (body) => {
    await mount(body);
    expect(apiFetch).not.toHaveBeenCalled();
    expect(card).not.toHaveBeenCalled();
  });

  it("supports an explicitly tenantless run and restores the previous context on close", async () => {
    const previous = { projectId: "previous-project", tenantId: "previous-tenant", environmentId: "previous-branch" };
    setApiEnvironmentContext(previous);
    vi.mocked(apiFetch).mockResolvedValue({ id: RUN, project_id: PROJECT, tenant_id: null, project_branch_id: null, status: "pending_approval", parameters: {} });
    const { transport } = await mount({ id: RUN, project_id: PROJECT, tenant_id: null, project_branch_id: null });
    expect(card).toHaveBeenCalledOnce();
    expect(getApiEnvironmentContext()).toEqual({ projectId: PROJECT, tenantId: null, environmentId: null });
    await act(async () => root.render(<PublicAppOperationReview publication={LINK} selection={null} transport={transport} onClose={vi.fn()} />));
    expect(getApiEnvironmentContext()).toBe(previous);
  });


  it("refuses a native response associated with another tenant", async () => {
    vi.mocked(apiFetch).mockResolvedValue({ id: RUN, project_id: PROJECT, tenant_id: PROJECT, project_branch_id: null, status: "pending_approval", parameters: {} });
    await mount();
    expect(card).not.toHaveBeenCalled();
  });

  it("does not overwrite a context another owner installed before the dialog closed", async () => {
    vi.mocked(apiFetch).mockResolvedValue({ id: RUN, project_id: PROJECT, tenant_id: TENANT, project_branch_id: null, status: "pending_approval", parameters: {} });
    const { transport } = await mount();
    const unrelated = { projectId: "new-project", tenantId: "new-tenant", environmentId: null };
    setApiEnvironmentContext(unrelated);
    await act(async () => root.render(<PublicAppOperationReview publication={LINK} selection={null} transport={transport} onClose={vi.fn()} />));
    expect(getApiEnvironmentContext()).toBe(unrelated);
  });

});
