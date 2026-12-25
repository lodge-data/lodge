// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const update = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("./appPublication", () => ({ updatePublicAppSources: update }));

import type { PublicAppSource } from "./appPublication";
import { PublishedAppSources, SourceProjectChoices } from "./PublicAppSources";

const projects = [
  { id: "home", name: "Home" },
  { id: "a", name: "Alpha" },
  { id: "b", name: "Beta" },
];
const source = (id: string, status: PublicAppSource["status"]) => ({
  project_id: id,
  project_name: id,
  status,
  approved_at: null,
  revoked_at: null,
  reading: status === "approved",
});

let root: Root;
let node: HTMLDivElement;
async function mount(element: React.ReactElement) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () => root.render(element));
}
const boxes = () => [...node.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];

beforeEach(() => {
  vi.clearAllMocks();
  apiFetch.mockResolvedValue(projects);
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

it("offers the projects the person reads except the app's own", async () => {
  const onChange = vi.fn();
  await mount(
    <SourceProjectChoices appProjectId="home" selected={[]} onChange={onChange} declared={[]} />,
  );
  expect(node.textContent).toContain("Alpha");
  expect(node.textContent).toContain("Beta");
  expect(node.textContent).not.toContain("Home");
  await act(async () => boxes()[0].click());
  expect(onChange).toHaveBeenCalledWith(["a"]);
});

it("shows where each saved request stands", async () => {
  await mount(
    <SourceProjectChoices
      appProjectId="home"
      selected={["a", "b"]}
      onChange={vi.fn()}
      declared={[source("a", "pending"), source("b", "approved")]}
    />,
  );
  expect(node.textContent).toContain("Waiting for approval");
  expect(node.textContent).toContain("Approved");
  expect(node.textContent).toContain("the app reads nothing from it until they approve");
});

it("keeps a saved source the person can no longer read so it can be removed", async () => {
  const onChange = vi.fn();
  await mount(
    <SourceProjectChoices
      appProjectId="home"
      selected={["gone"]}
      onChange={onChange}
      declared={[source("gone", "approved")]}
    />,
  );
  expect(node.textContent).toContain("A project you cannot read");
  await act(async () => boxes().at(-1)!.click());
  expect(onChange).toHaveBeenCalledWith([]);
});

it("says when the projects cannot be loaded", async () => {
  apiFetch.mockRejectedValue(new Error("offline"));
  await mount(
    <SourceProjectChoices appProjectId="home" selected={[]} onChange={vi.fn()} declared={[]} />,
  );
  expect(node.querySelector('[role="alert"]')?.textContent).toContain("could not be loaded");
});

it("saves the complete list and reports the new state", async () => {
  const onSaved = vi.fn();
  const saved = { publication: { sources: [source("a", "pending"), source("b", "pending")] } };
  update.mockResolvedValue(saved);
  await mount(
    <PublishedAppSources
      workspaceId="w"
      appProjectId="home"
      declared={[source("a", "approved")]}
      onSaved={onSaved}
    />,
  );
  expect([...node.querySelectorAll("button")].some((b) => b.textContent?.includes("Save"))).toBe(
    false,
  );
  await act(async () => boxes()[1].click());
  const save = [...node.querySelectorAll("button")].find((b) =>
    b.textContent?.includes("Save source projects"),
  )!;
  await act(async () => save.click());
  expect(update).toHaveBeenCalledWith("w", ["a", "b"]);
  expect(onSaved).toHaveBeenCalledWith(saved);
});

it("shows the server's refusal when saving fails", async () => {
  update.mockRejectedValue(new Error("A source project must be a project you can read."));
  await mount(
    <PublishedAppSources workspaceId="w" appProjectId="home" declared={[]} onSaved={vi.fn()} />,
  );
  await act(async () => boxes()[0].click());
  const save = [...node.querySelectorAll("button")].find((b) =>
    b.textContent?.includes("Save source projects"),
  )!;
  await act(async () => save.click());
  expect(node.querySelector('[role="alert"]')?.textContent).toContain("must be a project");
});
