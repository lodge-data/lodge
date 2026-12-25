// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import type { Options } from "@/modules/admin/dataAccess/api";
import { emptySubject } from "./api";

const accessRequest = vi.fn();
vi.mock("@/modules/admin/dataAccess/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/modules/admin/dataAccess/api")>()),
  accessRequest: (...args: unknown[]) => accessRequest(...args),
}));
vi.mock("@/modules/admin/dataAccess/jobState", () => ({
  running: () => false,
  useAccessJob: () => ({ job: null, error: "" }),
}));

const { SubjectEditor } = await import("./SubjectEditor");

const options: Options = {
  users: [{ id: "user-1", name: "Ada" }],
  groups: [],
  roles: [],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [],
  capabilities: [],
};

function button(host: HTMLElement, text: string) {
  const found = [...host.querySelectorAll("button")].find(
    (item) => item.textContent === text,
  );
  if (!found) throw new Error(`no button ${text}`);
  return found;
}

it("links a hypothetical viewer only to records a person can be linked to", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  accessRequest.mockResolvedValue({ job_id: "job" });
  const host = document.createElement("div");
  document.body.append(host);
  const context = { projectId: "project", tenantId: null };
  await act(async () =>
    createRoot(host).render(
      <SubjectEditor
        context={context}
        options={options}
        apps={[]}
        guests={[]}
        subject={emptySubject("hypothetical_member")}
        linked={[]}
        onChange={() => undefined}
      />,
    ),
  );
  await act(async () => button(host, "Link a record").click());
  const input = host.querySelector<HTMLInputElement>(
    'input[aria-label="Find record"]',
  )!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!.call(input, "Marjory");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => button(host, "Search").click());
  expect(accessRequest).toHaveBeenCalledWith(
    context,
    "/check",
    "POST",
    expect.objectContaining({ query: "Marjory", link_target: true }),
  );
});
