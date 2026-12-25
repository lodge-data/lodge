import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { ProjectNavigation } from "./ProjectNavigation";

let complete = false;
let pending = 0;
let unapproved = 0;
let capabilities = new Set<string>();
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: (name: string) => capabilities.has(name),
  }),
}));
vi.mock("@/modules/setup/useProjectSetup", () => ({
  useProjectSetup: () => ({
    setup: { complete, pending_input_requests: pending, unapproved_access_changes: unapproved },
  }),
}));
vi.mock("@/modules/ontology-studio/useOpenProjectStudio", () => ({
  useOpenProjectStudio: () => vi.fn(),
}));

function render() {
  return renderToStaticMarkup(
    <MemoryRouter
      initialEntries={["/projects/p/research?conversation=chat&agent=closed"]}
    >
      <ProjectNavigation projectId="p" collapsed={false} />
    </MemoryRouter>,
  );
}

it("has one Ontology Studio destination, keeps Apps in Library, and labels unfinished setup", () => {
  capabilities = new Set(["agent.use"]);
  complete = false;
  pending = 0;
  const html = render();
  expect(html).toContain('aria-label="Data Map"');
  expect(html).not.toContain('aria-label="Data"');
  expect(html).not.toContain('aria-label="Apps"');
  expect(html).toContain("Finish setup");
  expect(html).toContain("conversation=chat");
  expect(html).toContain("agent=closed");
  expect(html).not.toContain('aria-label="Members"');
  expect(html).not.toContain('aria-label="Branches"');
  expect(html).not.toContain('aria-label="Apps &amp; API access"');
});

it("keeps setup accessible after the checklist is complete", () => {
  capabilities = new Set(["agent.use", "project.member.manage", "branch.read", "app.write"]);
  complete = true;
  pending = 0;
  const html = render();
  expect(html).toContain('aria-label="Members"');
  expect(html).toContain('aria-label="Branches"');
  expect(html).toContain('aria-label="Apps &amp; API access"');
  expect(html).not.toContain("Finish setup");
  expect(html).toContain('aria-label="Setup"');
});

it("shows setup attention when a new question arrives after the checklist", () => {
  capabilities = new Set(["agent.use"]);
  complete = true;
  pending = 1;
  expect(render()).toContain('aria-label="Setup · Review questions"');
});

it("shows setup attention for access changes nobody approved, ahead of anything else", () => {
  capabilities = new Set(["agent.use"]);
  complete = false;
  pending = 1;
  unapproved = 3;
  expect(render()).toContain('aria-label="Setup · Review access"');
  unapproved = 0;
  complete = true;
  pending = 0;
  expect(render()).not.toContain('aria-label="Setup ·');
});

it("does not show setup to a person without access to it", () => {
  capabilities = new Set();
  const html = render();
  expect(html).not.toContain('aria-label="Setup');
  expect(html).not.toContain('aria-label="Data Map"');
  expect(html).not.toContain('aria-label="Connections"');
  expect(html).toContain('href="/projects/p/workspace"');
  expect(html).not.toContain('/projects/p/research?');
});

it("lists the App store right after Library for people who can install apps", () => {
  capabilities = new Set(["agent.use", "app.write"]);
  const html = render();
  const library = html.indexOf('aria-label="Library"');
  const store = html.indexOf('aria-label="App store"');
  expect(library).toBeGreaterThan(-1);
  expect(store).toBeGreaterThan(library);
  expect(html.indexOf('aria-label="Data Map"')).toBeGreaterThan(store);
  expect(html).toContain(
    `page=${encodeURIComponent("/projects/p/store")}`,
  );
});

it("hides the App store from people who cannot install apps", () => {
  capabilities = new Set(["agent.use"]);
  expect(render()).not.toContain('aria-label="App store"');
});
