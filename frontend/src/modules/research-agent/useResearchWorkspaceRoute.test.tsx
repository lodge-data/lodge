// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import {
  MemoryRouter,
  useLocation,
  type SetURLSearchParams,
} from "react-router-dom";
import { afterEach, beforeEach, expect, it } from "vitest";
import { useResearchWorkspaceRoute } from "./useResearchWorkspaceRoute";

let host: HTMLDivElement;
let root: Root;
let update: SetURLSearchParams;
const locator = "#locator=%7B%22row_key%22%3A%22stable-row%22%7D";

function RouteProbe() {
  update = useResearchWorkspaceRoute().setSearchParams;
  const location = useLocation();
  return <output>{location.pathname + location.search + location.hash}</output>;
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function mount(query: string) {
  await act(async () => {
    root.render(
      <MemoryRouter
        initialEntries={[`/projects/project/research?${query}${locator}`]}
      >
        <RouteProbe />
      </MemoryRouter>,
    );
  });
}

it("keeps the source row when a workspace launch establishes its conversation", async () => {
  await mount("workspace_kind=spreadsheet&workspace_id=workbook");
  await act(async () => update({ conversation: "created" }, { replace: true }));
  expect(host.textContent).toBe(
    `/projects/project/research?conversation=created&agent=closed${locator}`,
  );
});

it("keeps the citation through functional query updates in the same conversation", async () => {
  await mount(
    "conversation=existing&workspace_kind=spreadsheet&workspace_id=workbook",
  );
  await act(async () =>
    update(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete("workspace_kind");
        next.delete("workspace_id");
        next.set("agent", "closed");
        return next;
      },
      { replace: true },
    ),
  );
  expect(host.textContent).toBe(
    `/projects/project/research?conversation=existing&agent=closed${locator}`,
  );
});

it("clears the old source locator when switching conversations", async () => {
  await mount("conversation=old&agent=closed");
  await act(async () => update({ conversation: "different" }));
  expect(host.textContent).toBe(
    "/projects/project/research?conversation=different",
  );
});

it("keeps a workspace conversation closed during later route updates", async () => {
  await mount("conversation=existing&agent=closed");
  await act(async () =>
    update({ conversation: "existing", tab: "schema" }, { replace: true }),
  );
  expect(host.textContent).toBe(
    `/projects/project/research?conversation=existing&tab=schema&agent=closed${locator}`,
  );
});

it("leaves ordinary chat conversations open", async () => {
  await mount("conversation=existing");
  await act(async () => update({ conversation: "existing", tab: "history" }));
  expect(host.textContent).toBe(
    `/projects/project/research?conversation=existing&tab=history${locator}`,
  );
});

it("clears the locator with a cleared conversation", async () => {
  await mount("conversation=old");
  await act(async () => update({}));
  expect(host.textContent).toBe("/projects/project/research");
});
