import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { UnapprovedChangesCard } from "./UnapprovedChangesCard";

let unapproved: number | undefined = 0;
vi.mock("@/modules/setup/useProjectSetup", () => ({
  useProjectSetup: () => ({
    setup:
      unapproved === undefined
        ? null
        : { unapproved_access_changes: unapproved },
  }),
}));

afterEach(() => {
  unapproved = 0;
});

function render() {
  return renderToStaticMarkup(
    <MemoryRouter>
      <UnapprovedChangesCard projectId="project 1" />
    </MemoryRouter>,
  );
}

it("says how many access changes nobody approved, what that means, and opens them in one click", () => {
  unapproved = 36;
  const html = render();
  expect(html).toContain("36 access changes nobody approved");
  expect(html).toContain(
    "Some people can now open records that nobody accepted them opening.",
  );
  expect(html).toContain(
    'href="/admin/access-control?project=project%201&amp;tab=persona-checks"',
  );
  expect(html).toContain("Review them");
  expect(html).not.toContain("—");
});

it("reads one change in the singular", () => {
  unapproved = 1;
  const html = render();
  expect(html).toContain("1 access change nobody approved");
  expect(html).toContain("Review it");
});

it("shows nothing at zero, before setup loads, or to someone the server counts none for", () => {
  unapproved = 0;
  expect(render()).toBe("");
  unapproved = undefined;
  expect(render()).toBe("");
});

it("uses the count the page already holds instead of reading setup again", () => {
  unapproved = 9;
  const html = renderToStaticMarkup(
    <MemoryRouter>
      <UnapprovedChangesCard projectId="p" count={1} />
    </MemoryRouter>,
  );
  expect(html).toContain("1 access change nobody approved");
  expect(html).toContain("Review it");
  expect(
    renderToStaticMarkup(
      <MemoryRouter>
        <UnapprovedChangesCard projectId="p" count={0} />
      </MemoryRouter>,
    ),
  ).toBe("");
});
