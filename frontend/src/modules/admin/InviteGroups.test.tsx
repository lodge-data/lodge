// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { InviteGroups } from "./InviteGroups";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));

const host = document.createElement("div");
const root = createRoot(host);
let selected: string[] = [];
function Form() {
  const [groups, setGroups] = useState<string[]>([]);
  selected = groups;
  return <InviteGroups tenantId="t1" selected={groups} onChange={setGroups} />;
}
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  apiFetch.mockResolvedValue([
    {
      id: "g1",
      tenant_id: "t1",
      name: "Interns",
      member_count: 0,
      project_grant_count: 1,
    },
    {
      id: "g2",
      tenant_id: "t2",
      name: "Other organization",
      member_count: 3,
      project_grant_count: 2,
    },
  ]);
});
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
it("lists only the invitee's organization groups and toggles them", async () => {
  await act(async () => root.render(<Form />));
  expect(apiFetch).toHaveBeenCalledWith(
    "/groups",
    expect.objectContaining({ headers: { "X-Tenant-Id": "t1" } }),
  );
  expect(host.textContent).toContain("Interns");
  expect(host.textContent).not.toContain("Other organization");
  const check = host.querySelector<HTMLInputElement>('input[type="checkbox"]');
  await act(async () => check?.click());
  expect(selected).toEqual(["g1"]);
  await act(async () => check?.click());
  expect(selected).toEqual([]);
});
it("reports a failed group load", async () => {
  apiFetch.mockRejectedValueOnce(new Error("Groups unavailable"));
  await act(async () => root.render(<Form />));
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Groups unavailable",
  );
});
