// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import type { Options } from "./api";

const accessRequest = vi.fn();
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  accessRequest: (...args: unknown[]) => accessRequest(...args),
}));
vi.mock("./jobState", () => ({
  running: () => false,
  useAccessJob: () => ({ job: null, error: "" }),
}));

const { PersonLinks } = await import("./PersonLinks");
type PersonLink = import("./PersonLinks").PersonLink;

const options: Options = {
  users: [],
  groups: [],
  roles: [],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [],
  capabilities: [],
};
const context = { projectId: "project", tenantId: null };
const live = {
  entity_id: "live",
  name: "Marjory Brown",
  type: "staff_member",
};
const stale: PersonLink = {
  entity_id: "stale",
  name: "Marjory Pellor",
  type: "staff_member",
  state: "archived",
  replacement: live,
};

afterEach(() => {
  accessRequest.mockReset();
  document.body.innerHTML = "";
});

async function render(initial: PersonLink[], linking = false) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const seen: PersonLink[][] = [];
  function Harness() {
    const [links, setLinks] = useState(initial);
    seen.push(links);
    return (
      <PersonLinks
        context={context}
        options={options}
        principalId="user-1"
        principalKind="user"
        links={links}
        editable
        check
        busy={false}
        linking={linking}
        onToggleLinking={() => undefined}
        onLinks={(next) => setLinks(next)}
        onSave={() => undefined}
      />
    );
  }
  await act(async () => root.render(<Harness />));
  return { host, latest: () => seen[seen.length - 1] };
}

function button(host: HTMLElement, text: string) {
  const found = [...host.querySelectorAll("button")].find(
    (item) => item.textContent === text,
  );
  if (!found) throw new Error(`no button ${text}`);
  return found;
}

it("flags a stale link and repoints it to the live record in one click", async () => {
  const { host, latest } = await render([stale]);
  expect(host.textContent).toContain("Archived");
  await act(async () => button(host, "Use Marjory Brown").click());
  expect(latest()).toEqual([live]);
  expect(host.textContent).not.toContain("Archived");
});

it("flags a stale link with no live replacement without offering one", async () => {
  const { host } = await render([
    { ...stale, state: "merged", replacement: null },
  ]);
  expect(host.textContent).toContain("Merged");
  expect(host.textContent).not.toContain("Use ");
});

it("repointing never duplicates a record already linked", async () => {
  const { host, latest } = await render([stale, { ...live, state: "live" }]);
  await act(async () => button(host, "Use Marjory Brown").click());
  expect(latest().map((link) => link.entity_id)).toEqual(["live"]);
});

it("searches only records a person can be linked to", async () => {
  accessRequest.mockResolvedValue({ job_id: "job" });
  const { host } = await render([], true);
  const input = host.querySelector<HTMLInputElement>(
    'input[aria-label="Find record"]',
  )!;
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!;
    setter.call(input, "Marjory");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => button(host, "Search").click());
  expect(accessRequest).toHaveBeenCalledWith(context, "/check", "POST", {
    principal_kind: "user",
    principal_id: "user-1",
    asset_kind: "entity",
    query: "Marjory",
    offset: 0,
    link_target: true,
  });
});
