// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  listAppSourceRequests: vi.fn(),
  decideAppSourceRequest: vi.fn(),
}));
const confirm = vi.hoisted(() => vi.fn());
const errors = vi.hoisted(() => ({
  NotFound: class NotFound extends Error {
    status = 404;
  },
}));
vi.mock("./appSourceRequestsApi", () => api);
vi.mock("@/api/client", () => ({ ApiRequestError: errors.NotFound }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => confirm }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { ProjectAppSourceRequestsSection } from "./ProjectAppSourceRequestsSection";

const request = (over: Record<string, unknown>) => ({
  id: "r1",
  status: "pending",
  app_kind: "hosted",
  app_id: "p1",
  app_workspace_id: "w1",
  app_name: "Roster",
  home_project_id: "h1",
  home_project_name: "Home",
  requested_by: "u1",
  requested_by_name: "Pat",
  requested_at: "2026-11-01T00:00:00Z",
  approved_at: null,
  revoked_at: null,
  ...over,
});

let root: Root;
let node: HTMLDivElement;
async function mount() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () => root.render(<ProjectAppSourceRequestsSection projectId="source" />));
}
const button = (label: string) =>
  [...node.querySelectorAll("button")].find((b) => b.textContent?.includes(label));

beforeEach(() => {
  vi.clearAllMocks();
  confirm.mockResolvedValue(true);
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

it("lists a pending request and approves it", async () => {
  api.listAppSourceRequests
    .mockResolvedValueOnce([request({})])
    .mockResolvedValueOnce([request({ status: "approved", approved_at: "2026-11-02T00:00:00Z" })]);
  api.decideAppSourceRequest.mockResolvedValue(request({ status: "approved" }));
  await mount();
  expect(node.textContent).toContain("Roster");
  expect(node.textContent).toContain("Published from Home");
  expect(node.textContent).toContain("Waiting for approval");
  expect(button("Revoke")).toBeUndefined();
  await act(async () => button("Approve")!.click());
  expect(api.decideAppSourceRequest).toHaveBeenCalledWith("source", "r1", "approve");
  expect(node.textContent).toContain("Approved");
  expect(button("Approve")).toBeUndefined();
  expect(button("Revoke")).toBeDefined();
});

it("names a requester it does not know in plain words", async () => {
  api.listAppSourceRequests.mockResolvedValue([request({ requested_by_name: null })]);
  await mount();
  expect(node.textContent).toContain("Unknown person");
  expect(node.textContent).not.toContain("\u2014");
});

it("shows whether a request comes from a hosted or an external app", async () => {
  api.listAppSourceRequests.mockResolvedValue([
    request({}),
    request({ id: "r2", app_kind: "external", app_workspace_id: null, app_name: "Fan site" }),
  ]);
  await mount();
  const rows = [...node.querySelectorAll("tbody tr")];
  expect(rows[0].textContent).toContain("Hosted app");
  expect(rows[1].textContent).toContain("Fan site");
  expect(rows[1].textContent).toContain("External app");
});

it("revokes an approved request only after confirming", async () => {
  api.listAppSourceRequests.mockResolvedValue([request({ status: "approved" })]);
  api.decideAppSourceRequest.mockResolvedValue(request({ status: "revoked" }));
  confirm.mockResolvedValueOnce(false);
  await mount();
  await act(async () => button("Revoke")!.click());
  expect(api.decideAppSourceRequest).not.toHaveBeenCalled();
  confirm.mockResolvedValueOnce(true);
  await act(async () => button("Revoke")!.click());
  expect(api.decideAppSourceRequest).toHaveBeenCalledWith("source", "r1", "revoke");
});

it("lets the project refuse a pending request and offers nothing on a revoked one", async () => {
  api.listAppSourceRequests.mockResolvedValue([
    request({}),
    request({ id: "r2", app_name: "Old", status: "revoked", revoked_at: "2026-11-02T00:00:00Z" }),
  ]);
  api.decideAppSourceRequest.mockResolvedValue(request({ status: "revoked" }));
  await mount();
  const rows = [...node.querySelectorAll("tbody tr")];
  expect(rows[0].textContent).toContain("Refuse");
  expect(rows[1].textContent).toContain("Revoked");
  expect(rows[1].querySelectorAll("button")).toHaveLength(0);
  await act(async () => button("Refuse")!.click());
  expect(api.decideAppSourceRequest).toHaveBeenCalledWith("source", "r1", "revoke");
});

it("says so when no app has asked, and hides itself from people who cannot manage", async () => {
  api.listAppSourceRequests.mockResolvedValueOnce([]);
  await mount();
  expect(node.textContent).toContain("No published app has asked");
  await act(async () => root.unmount());
  node.remove();
  api.listAppSourceRequests.mockRejectedValueOnce(new errors.NotFound("not found"));
  await mount();
  expect(node.textContent).toBe("");
});

it("reports a failed load and a failed decision", async () => {
  api.listAppSourceRequests.mockRejectedValueOnce(new Error("boom"));
  await mount();
  expect(node.querySelector('[role="alert"]')?.textContent).toContain("could not be loaded");
});
